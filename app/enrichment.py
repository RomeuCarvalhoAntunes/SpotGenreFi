"""Consultas por gravação. Letras permanecem somente na memória da análise."""

from collections import OrderedDict
import re
import time
import threading
from urllib.parse import urlparse
from urllib.parse import quote

import httpx

from app.taxonomy import normalize
from app.jobs import RequestGate, SourceStopGroup, check_stop
from app.evidence import SourceError
from app.providers import (
    PROVIDERS,
    LISTENBRAINZ_BATCH_SIZE,
    PROVIDER_HOSTS,
    LRCLIB_QUERY_VERSION,
)
from app.models import utcnow
from app.retry import retry_after_seconds, retry_delay, register_failure


from app.language_detection import (
    LANGUAGE_ANALYSIS_VERSION,
    analyze_lyrics,
    language_detector as language_detector,
)


def words(value):
    return re.sub(r"[^a-z0-9]+", " ", normalize(value)).strip()


def artist_words(value):
    return re.sub(r"(?<=\S)\s+(?:and|e|y)\s+(?=\S)", " ", words(value))


def title_identity(title):
    # Créditos no final podem mudar de campo entre serviços. O nome da versão fica.
    match = re.search(
        r"\s*[\[(\-]?\s*\b(?:feat\.?|ft\.?|featuring)\s+(.+?)[\])]?$", title, re.I
    )
    return words(title[: match.start()] if match else title), (
        words(match[1]) if match else ""
    )


def version_terms(title):
    value = " " + title_identity(title)[0] + " "
    return {
        canonical
        for canonical, variants in {
            "live": ("live", "ao vivo"),
            "remix": ("remix",),
            "cover": ("cover",),
            "instrumental": ("instrumental",),
            "acoustic": ("acoustic", "acustico"),
            "remaster": ("remaster", "remastered", "remasterizado"),
        }.items()
        if any(" " + variant + " " in value for variant in variants)
    }


def same_recording(track, title, artists, duration=None):
    expected_title, expected_credits = title_identity(track.title)
    actual_title, actual_credits = title_identity(title)
    if (
        not expected_title
        or expected_title != actual_title
        or version_terms(track.title) != version_terms(title)
    ):
        return False
    expected = [
        artist_words(artist["name"]) for artist in track.artists if artist.get("name")
    ]
    actual = [artist_words(name) for name in artists if name]
    if not expected or not actual:
        return False
    # A identidade principal precisa ser explícita, mesmo em créditos agrupados.
    parts = [
        artist_words(part)
        for name in artists
        for part in re.split(
            r"\s+(?:feat\.?|ft\.?|featuring|with|and|e|y)\s+|[,;&]", name, flags=re.I
        )
    ]
    if expected[0] not in actual + parts:
        return False
    credits = " " + " ".join(actual + parts + [actual_credits]) + " "
    if not all(
        name in actual + parts or " " + name + " " in credits for name in expected
    ):
        return False
    # Um crédito explícito divergente também indica outra gravação.
    if (
        expected_credits
        and actual_credits
        and artist_words(expected_credits) != artist_words(actual_credits)
    ):
        return False
    if (
        duration is not None
        and track.duration_ms
        and abs(track.duration_ms - duration) > 2000
    ):
        return False
    return True


def choose_recording(track, records):
    candidates = {}
    for recording in records:
        if not isinstance(recording, dict):
            continue
        artists = [
            credit.get("artist", {}).get("name", "")
            for credit in recording.get("artist-credit", [])
            if isinstance(credit, dict)
        ]
        if same_recording(
            track, recording.get("title", ""), artists, recording.get("length")
        ):
            candidates[recording.get("id")] = recording
    return next(iter(candidates.values())) if len(candidates) == 1 else None


def lyrics_primary_credit_match(track, item):
    """Aceita crédito secundário omitido somente com álbum e duração exatos."""
    if len(track.artists) < 2 or not track.album or not track.duration_ms:
        return False
    if (
        artist_words(item.get("artistName", ""))
        != artist_words(track.artists[0].get("name", ""))
        or words(item.get("albumName", "")) != words(track.album)
        or words(item.get("trackName", "")) != words(track.title)
    ):
        return False
    duration = item.get("duration")
    if type(duration) not in (int, float) or duration <= 0:
        return False
    from types import SimpleNamespace

    primary = SimpleNamespace(
        title=track.title, artists=track.artists[:1], duration_ms=track.duration_ms
    )
    return same_recording(
        primary,
        item.get("trackName", ""),
        [item.get("artistName", "")],
        round(duration * 1000),
    )


def choose_lyrics(track, records, *, allow_primary_credit=False):
    candidates = []
    for item in records:
        if not isinstance(item, dict):
            continue
        duration = item.get("duration")
        duration = (
            round(duration * 1000)
            if isinstance(duration, (int, float)) and duration > 0
            else None
        )
        if track.duration_ms and duration is None:
            continue
        if same_recording(
            track, item.get("trackName", ""), [item.get("artistName", "")], duration
        ) or (allow_primary_credit and lyrics_primary_credit_match(track, item)):
            candidates.append(item)
    exact_album = [
        item
        for item in candidates
        if words(item.get("albumName", "")) == words(track.album) and track.album
    ]
    if exact_album:
        candidates = exact_album
    if not candidates:
        return None
    # Várias edições do álbum podem compartilhar a mesma letra; divergências exigem revisão.
    identities = {
        (
            item.get("instrumental") is True,
            (item.get("plainLyrics") or item.get("syncedLyrics") or "").strip(),
        )
        for item in candidates
    }
    return candidates[0] if len(identities) == 1 else None


def lyrics_fallback_queries(track, previous_query_version=""):
    """Amplia a recuperação de candidatos, sem alterar a validação da gravação."""
    if previous_query_version == LRCLIB_QUERY_VERSION:
        return []
    title = title_identity(track.title)[0]
    artist = artist_words(track.artists[0].get("name", "")) if track.artists else ""
    if not title or not artist:
        return []
    queries = []
    if previous_query_version != "lyrics-search-3":
        queries.append(("normalized_credit", {"q": title + " " + artist}))
    queries.append(("title_search", {"q": title}))
    return queries


def decode_reply(provider, status, data, collection=False, content_type=""):
    code = (
        data.get("error") if provider == "lastfm" and isinstance(data, dict) else None
    )
    code = int(code) if str(code).isdigit() else None
    if provider == "lastfm" and code:
        if code == 7 or (
            code == 6 and "not found" in str(data.get("message", "")).lower()
        ):
            return None
        outcome = {
            4: "authorization",
            9: "authorization",
            10: "authorization",
            26: "authorization",
            33: "authorization",
            29: "rate_limit",
            11: "unavailable",
            16: "unavailable",
        }.get(code, "invalid_response")
        message = {
            "authorization": "Last.fm rejeitou a chave ou a autorização. Confira sua chave e o acesso à API.",
            "rate_limit": "Last.fm limitou as consultas. Aguarde para tentar novamente.",
            "unavailable": "Last.fm está temporariamente indisponível.",
            "invalid_response": "Last.fm recusou a consulta. Confira a identidade e os parâmetros da faixa.",
        }[outcome]
        if code == 33:
            message = "Last.fm exige uma assinatura Pro ativa na conta proprietária da chave para consultar este método."
        raise SourceError(outcome, message, status, code)
    if status == 404:
        return None
    if status in (401, 403):
        raise SourceError(
            "authorization", "A fonte rejeitou a autorização ou o acesso à API.", status
        )
    if status == 429:
        raise SourceError(
            "rate_limit", "A fonte atingiu seu limite de consultas.", status
        )
    if status >= 500:
        if (
            provider == "musicbrainz"
            and status == 503
            and isinstance(data, dict)
            and re.search(r"rate[ -]?limit", str(data.get("error", "")), re.I)
        ):
            raise SourceError(
                "rate_limit", "MusicBrainz limitou a frequência das consultas.", status
            )
        raise SourceError(
            "unavailable", "A fonte está temporariamente indisponível.", status
        )
    if status != 200:
        raise SourceError(
            "invalid_response", f"A fonte recusou a consulta (HTTP {status}).", status
        )
    if not isinstance(data, list if collection else dict):
        received = (
            "HTML"
            if "html" in content_type.lower()
            else (
                "uma lista JSON"
                if isinstance(data, list)
                else (
                    "um objeto JSON"
                    if isinstance(data, dict)
                    else "conteúdo sem o formato JSON esperado"
                )
            )
        )
        expected = "uma lista JSON" if collection else "um objeto JSON"
        raise SourceError(
            "invalid_response",
            f"A fonte devolveu {received}; era esperado {expected} (HTTP {status}).",
            status,
        )
    return data


class Enricher:
    def __init__(self, settings):
        self.settings = settings
        self.http = httpx.Client(
            timeout=25,
            headers={
                "User-Agent": "GenreFi/1.0 (personal local catalog)",
                "Accept": "application/json",
            },
        )
        self.cancel_event = threading.Event()
        self.context = threading.local()
        self.provider_events = {name: threading.Event() for name in PROVIDER_HOSTS}
        self.provider_events["wikidata_direct"] = self.provider_events["wikidata"]
        self.gates = {
            # Uma única porta de entrada para buscas, lotes, obras e tentativas.
            # O intervalo é compartilhado pelos workers deste Enricher.
            "musicbrainz.org": RequestGate(1.0),
            "ws.audioscrobbler.com": RequestGate(0.5),
            "lrclib.net": RequestGate(0.25),
            "query-next.wikidata.org": RequestGate(1.1),
            "api.listenbrainz.org": RequestGate(1.1),
            "api.discogs.com": RequestGate(1.1),
            "api.genius.com": RequestGate(1.0),
            "genius.com": RequestGate(2.0),
        }
        self.discogs_cache = OrderedDict()
        self.discogs_search_cache = OrderedDict()
        self.musicbrainz_cache = OrderedDict()
        self.discogs_lock = threading.RLock()
        self.lastfm_browser = None
        self.genius_reader = None
        self.gates["www.last.fm"] = RequestGate(5)

    def genius_web(self, track, saved=None):
        from app.genius_web import collect

        return collect(self, track, saved)

    def close_browser(self):
        if self.lastfm_browser is not None:
            try:
                self.lastfm_browser.close()
            finally:
                self.lastfm_browser = None

    def close_genius(self):
        reader, self.genius_reader = self.genius_reader, None
        close = getattr(reader, "close", None)
        if close is not None:
            close()

    def reset_sources(self):
        for event in self.provider_events.values():
            event.clear()
        self.musicbrainz_cache.clear()
        self.close_genius()
        with self.discogs_lock:
            self.discogs_cache.clear()
            self.discogs_search_cache.clear()

    def defer_provider(self, provider, seconds):
        host = (
            "www.last.fm"
            if provider == "lastfm" and self.settings.lastfm_mode == "web"
            else PROVIDER_HOSTS[provider]
        )
        self.gates[host].defer(seconds)

    def recover(self, provider, error, metadata):
        """A espera da última falha também protege a consulta da próxima música."""
        remaining = register_failure(metadata)
        if (
            error.http_status
            and 400 <= error.http_status < 500
            and error.http_status != 429
        ):
            return False, 0
        if error.outcome not in {"unavailable", "rate_limit", "invalid_response"}:
            return False, 0
        gate = self.gates[PROVIDER_HOSTS[provider]]
        if provider == "musicbrainz" and error.outcome in {"unavailable", "rate_limit"}:
            gate.penalize()
        delay = retry_delay(provider, metadata["failures"] - 1, error.retry_after)
        gate.defer(delay)
        waiter = getattr(self.context, "wait", None)
        if waiter:
            waiter(delay, str(error))
        return remaining, delay

    def request(
        self, url, params=None, collection=False, *, json_body=None, form_body=None
    ):
        host = urlparse(url).hostname
        gate = self.gates[host]
        provider = next(
            name for name, domain in PROVIDER_HOSTS.items() if domain == host
        )
        cache_key = (url, tuple(sorted((params or {}).items())))
        if (
            provider == "musicbrainz"
            and json_body is None
            and cache_key in self.musicbrainz_cache
        ):
            check_stop(self.cancel_event)
            if self.provider_events[provider].is_set():
                from app.jobs import SourceStopped

                raise SourceStopped()
            self.musicbrainz_cache.move_to_end(cache_key)
            report = getattr(self.context, "report", None)
            if report:
                report(
                    "cached",
                    "Resposta MusicBrainz idêntica reutilizada nesta execução; sem nova requisição.",
                )
            return self.musicbrainz_cache[cache_key]
        for attempt in range(3):
            report = getattr(self.context, "report", None) or (
                lambda state, message: None
            )
            gate.wait(
                self.cancel_event,
                SourceStopGroup(
                    self.provider_events[provider],
                    getattr(self.context, "source_stop", None),
                ),
                report,
            )
            method = "POST" if json_body is not None or form_body is not None else "GET"
            report("request", f"{method} {host}{urlparse(url).path}")
            metadata = getattr(self.context, "metadata", None)
            if metadata is None:
                metadata = self.context.metadata = {}
            metadata["requests"] = metadata.get("requests", 0) + 1
            started = time.monotonic()
            try:
                headers = (
                    {"Authorization": f"Discogs token={self.settings.discogs_token}"}
                    if provider == "discogs" and self.settings.discogs_token
                    else {}
                )
                if provider == "musicbrainz":
                    headers["User-Agent"] = (
                        f"GenreFi/1.0 ({self.settings.contact or 'personal local catalog'})"
                    )
                if provider == "genius_language":
                    headers["Authorization"] = (
                        "Bearer " + self.settings.genius_access_token
                    )
                if provider == "wikidata":
                    headers["User-Agent"] = (
                        "GenreFi/1.0 (https://github.com/RomeuCarvalhoAntunes/SpotGenreFi; "
                        + (self.settings.contact or "personal local catalog")
                        + ")"
                    )
                    headers["Accept"] = "application/sparql-results+json"
                response = self.http.request(
                    method,
                    url,
                    params=params,
                    headers=headers,
                    json=json_body,
                    **({"data": form_body} if form_body is not None else {}),
                )
            except httpx.HTTPError:
                metadata["http_status"] = None
                error = SourceError(
                    "unavailable",
                    "Falha de comunicação com a fonte; retome para tentar novamente.",
                )
                remaining, delay = self.recover(provider, error, metadata)
                if not remaining or attempt == 2:
                    raise error from None
                report("retry", "Falha de comunicação. Preparando nova tentativa.")
                continue
            metadata["http_status"] = response.status_code
            responses = metadata.setdefault("http_responses", {})
            code = str(response.status_code)
            responses[code] = responses.get(code, 0) + 1
            if (
                provider == "discogs"
                and response.headers.get("X-Discogs-Ratelimit-Remaining") == "0"
            ):
                gate.defer(60)
            try:
                data = response.json()
            except ValueError:
                data = None
            if (
                provider == "lastfm"
                and isinstance(data, dict)
                and str(data.get("error")).isdigit()
            ):
                metadata["service_code"] = str(data["error"])
            report(
                "response",
                f"HTTP {response.status_code} · {time.monotonic() - started:.1f}s",
            )
            try:
                reply = decode_reply(
                    provider,
                    response.status_code,
                    data,
                    collection=collection,
                    content_type=response.headers.get("content-type", ""),
                )
                if provider == "musicbrainz":
                    gate.recovered()
                    if reply is not None:
                        self.musicbrainz_cache[cache_key] = reply
                        if len(self.musicbrainz_cache) > 512:
                            self.musicbrainz_cache.popitem(last=False)
                return reply
            except SourceError as error:
                error.retry_after = retry_after_seconds(
                    response.headers.get("Retry-After")
                )
                remaining, delay = self.recover(provider, error, metadata)
                if not remaining or attempt == 2 or delay > 60:
                    raise
                report("waiting", f"{str(error)} Nova tentativa em {delay:.0f}s.")
        raise SourceError("unavailable", "Fonte indisponível.")

    def musicbrainz(self, track):
        from app.catalog_sources import musicbrainz_payload

        if not self.settings.contact:
            raise SourceError(
                "configuration",
                "Configure MUSICBRAINZ_CONTACT para identificar as consultas.",
            )

        def escape(value):
            return value.replace("\\", "\\\\").replace('"', '\\"')

        if not track.title or not track.artists:
            return {
                "matched": False,
                "reason": "Título ou créditos ausentes.",
            }, "https://musicbrainz.org"
        text_query = f'recording:"{escape(track.title)}" AND artist:"{escape(track.artists[0]["name"])}"'
        if re.fullmatch(r"[A-Za-z0-9]{12}", track.isrc or ""):
            data = self.request(
                f"https://musicbrainz.org/ws/2/isrc/{track.isrc.upper()}",
                {"inc": "artists+tags+work-rels", "fmt": "json"},
            )
            if data is not None:
                returned_isrc = data.get("isrc")
                if (
                    not isinstance(returned_isrc, str)
                    or returned_isrc.upper() != track.isrc.upper()
                    or not isinstance(data.get("recordings"), list)
                ):
                    raise SourceError(
                        "invalid_response", "MusicBrainz devolveu um ISRC incompatível."
                    )
                recording = choose_recording(track, data["recordings"])
                if recording:
                    payload = musicbrainz_payload(recording)
                    return (
                        payload,
                        "https://musicbrainz.org/recording/" + payload["recording_id"],
                    )
        data = self.request(
            "https://musicbrainz.org/ws/2/recording",
            {"query": text_query, "fmt": "json", "limit": 25},
        )
        if data is not None and not isinstance(data.get("recordings"), list):
            raise SourceError(
                "invalid_response",
                "MusicBrainz devolveu uma lista de gravações incompatível.",
            )
        recording = choose_recording(track, data["recordings"]) if data else None
        if not recording:
            return {
                "matched": False,
                "reason": "Gravação ausente ou com correspondências ambíguas após busca por identidade e título.",
            }, "https://musicbrainz.org"
        identity = recording.get("id", "")
        if not re.fullmatch(r"[0-9a-fA-F-]{36}", identity):
            raise SourceError(
                "invalid_response",
                "Identificador de gravação MusicBrainz incompatível.",
            )
        details = (
            self.request(
                f"https://musicbrainz.org/ws/2/recording/{identity}",
                {"inc": "tags+genres+isrcs+work-rels", "fmt": "json"},
            )
            or {}
        )
        if details.get("id") != identity:
            raise SourceError(
                "invalid_response", "MusicBrainz devolveu outra identidade de gravação."
            )
        payload = musicbrainz_payload(details)
        payload["tags"] = sorted(
            set(payload["tags"]) | set(musicbrainz_payload(recording)["tags"])
        )
        payload["recording_date"] = payload["recording_date"] or recording.get(
            "first-release-date", ""
        )
        return payload, "https://musicbrainz.org/recording/" + identity

    def listenbrainz_many(self, recording_ids):
        """Uma consulta por lote, usando somente MBIDs já verificados pelo MusicBrainz."""
        from app.catalog_sources import valid_mbid, listenbrainz_payload

        identities = list(dict.fromkeys(recording_ids))
        if (
            not identities
            or len(identities) > LISTENBRAINZ_BATCH_SIZE
            or not all(map(valid_mbid, identities))
        ):
            raise ValueError("Lote de gravações ListenBrainz inválido.")
        data = (
            self.request(
                "https://api.listenbrainz.org/1/metadata/recording/",
                json_body={"recording_mbids": identities, "inc": "tag"},
            )
            or {}
        )
        return {
            identity: (
                listenbrainz_payload(identity, data),
                "https://musicbrainz.org/recording/" + identity,
            )
            for identity in identities
        }

    def musicbrainz_search_many(self, tracks):
        """Busca Lucene em lote; candidatos ainda exigem validação por faixa."""
        from urllib.parse import urlencode
        from app.catalog_sources import musicbrainz_payload

        if not self.settings.contact:
            raise SourceError(
                "configuration",
                "Configure MUSICBRAINZ_CONTACT para identificar as consultas.",
            )
        if not 1 <= len(tracks) <= 10:
            raise ValueError("Lote MusicBrainz deve conter de 1 a 10 faixas.")

        def quote_term(value):
            return value.replace("\\", "\\\\").replace('"', '\\"')

        clauses = []
        for track in tracks:
            if not track.title or not track.artists:
                return None
            title = quote_term(track.title)
            artist = quote_term(track.artists[0]["name"])
            term = f'(recording:"{title}" AND artist:"{artist}")'
            if re.fullmatch(r"[A-Za-z0-9]{12}", track.isrc or ""):
                term = f'(isrc:"{track.isrc.upper()}" OR {term})'
            clauses.append(term)
        params = {"query": " OR ".join(clauses), "fmt": "json", "limit": 100}
        if len(urlencode(params)) > 6000:
            return None
        data = self.request("https://musicbrainz.org/ws/2/recording", params)
        if not isinstance(data, dict) or not isinstance(data.get("recordings"), list):
            raise SourceError("invalid_response", "Lista MusicBrainz incompatível.")
        count, recordings = data.get("count"), data["recordings"]
        if type(count) is not int or count != len(recordings) or count > 100:
            # Uma página parcial nunca pode comprovar ausência ou unicidade.
            return None
        results = {}
        for track in tracks:
            candidates = [
                item
                for item in recordings
                if isinstance(item, dict)
                and not (
                    track.isrc
                    and isinstance(item.get("isrcs"), list)
                    and item["isrcs"]
                    and track.isrc.upper()
                    not in {x.upper() for x in item["isrcs"] if isinstance(x, str)}
                )
            ]
            recording = choose_recording(track, candidates)
            payload = (
                musicbrainz_payload(recording)
                if recording
                else {
                    "matched": False,
                    "reason": "Sem correspondência única de identidade, título, versão, créditos e duração na busca MusicBrainz em lote.",
                }
            )
            payload["language_search_strategy"] = "lucene-batch-1"
            if recording:
                # Search não inclui as relações completas da gravação.
                payload = {
                    k: v
                    for k, v in payload.items()
                    if not k.startswith("language_metadata_")
                    and k not in {"language", "instrumental"}
                }
            results[track.uri] = (
                payload,
                (
                    "https://musicbrainz.org/recording/" + payload["recording_id"]
                    if recording
                    else "https://musicbrainz.org"
                ),
            )
        return results

    def musicbrainz_language(self, track, cached):
        """Busca somente metadados da gravação já identificada; sem áudio/letra."""
        from app.catalog_sources import valid_mbid
        from app.language_metadata import work_language_payload

        if not self.settings.contact:
            raise SourceError(
                "configuration",
                "Configure MUSICBRAINZ_CONTACT para consultar metadados de idioma.",
            )
        identity = cached.get("recording_id")
        if not valid_mbid(identity):
            raise SourceError(
                "invalid_response",
                "Sem identidade MusicBrainz verificada para consultar o idioma.",
            )
        data = (
            self.request(
                f"https://musicbrainz.org/ws/2/recording/{identity}",
                {"inc": "artists+work-rels", "fmt": "json"},
            )
            or {}
        )
        credits = [
            c.get("artist", {}).get("name", c.get("name", ""))
            for c in data.get("artist-credit", [])
            if isinstance(c, dict)
        ]
        if data.get("id") != identity or not same_recording(
            track, data.get("title", ""), credits, data.get("length")
        ):
            raise SourceError(
                "invalid_response",
                "Os metadados de idioma não correspondem à gravação atual.",
            )
        return {
            **{
                key: value
                for key, value in cached.items()
                if key != "_original_fetched_at"
            },
            **work_language_payload(data),
            "source_fetched_at": cached.get("source_fetched_at")
            or cached.get("_original_fetched_at", ""),
            "language_metadata_fetched_at": utcnow(),
        }, "https://musicbrainz.org/recording/" + identity

    def wikidata_many(self, identities):
        """Idioma declarado, em lotes de até 50 IDs públicos já verificados."""
        from app.wikidata_languages import language_query, parse_languages

        if not identities:
            return {}
        direct = bool(identities) and any(
            kind in {"spotify", "isrc"} for kind, _ in identities
        )
        if direct:
            from app.wikidata_direct import direct_query, parse_direct_languages

            query = direct_query(identities)
        else:
            query = language_query(identities)
        data = self.request(
            "https://query-next.wikidata.org/sparql",
            form_body={"query": query, "timeout": "20s"},
        )
        return (
            parse_direct_languages(data, identities)
            if direct
            else parse_languages(data, identities)
        )

    def discogs_release(self, identity):
        # A trava evita consultas duplicadas do mesmo lançamento entre workers.
        with self.discogs_lock:
            check_stop(self.cancel_event)
            if self.provider_events["discogs"].is_set():
                from app.jobs import SourceStopped

                raise SourceStopped()
            cached = self.discogs_cache.get(identity)
            if cached:
                self.discogs_cache.move_to_end(identity)
                report = getattr(self.context, "report", None)
                if report:
                    report(
                        "cached", "Detalhes do lançamento reutilizados nesta execução."
                    )
                return cached[1]
            data = self.request(f"https://api.discogs.com/releases/{identity}")
            if data is None:
                return None
            if data.get("id") != identity or not isinstance(
                data.get("tracklist"), list
            ):
                raise SourceError(
                    "invalid_response", "Discogs devolveu um lançamento incompatível."
                )
            for field in ("genres", "styles"):
                if not isinstance(data.get(field, []), list) or not all(
                    isinstance(tag, str) for tag in data.get(field, [])
                ):
                    raise SourceError(
                        "invalid_response", "Discogs devolveu estilos incompatíveis."
                    )
            # Não conservar imagens, dados de usuários ou do marketplace.
            release = {
                field: data[field]
                for field in ("id", "title", "artists", "tracklist", "genres", "styles")
                if field in data
            }
            release["_fetched_at"] = utcnow()
            self.discogs_cache[identity] = (time.monotonic(), release)
            if len(self.discogs_cache) > 256:
                self.discogs_cache.popitem(last=False)
            return release

    def discogs(self, track):
        from app.catalog_sources import discogs_payload

        if not self.settings.discogs_token:
            raise SourceError(
                "configuration",
                "Configure DISCOGS_TOKEN no .env para pesquisar lançamentos.",
            )
        if not track.album or not track.title or not track.artists:
            return {
                "matched": False,
                "reason": "Álbum, título ou créditos ausentes.",
            }, "https://www.discogs.com"
        releases = self.discogs_album(track)
        payload, url = discogs_payload(track, releases)
        return payload, url

    def discogs_album(self, track):
        # Uma pesquisa por álbum e crédito principal serve para todas as suas faixas.
        key = (words(track.album), artist_words(track.artists[0]["name"]))
        with self.discogs_lock:
            check_stop(self.cancel_event)
            if self.provider_events["discogs"].is_set():
                from app.jobs import SourceStopped

                raise SourceStopped()
            cached = self.discogs_search_cache.get(key)
            if cached:
                self.discogs_search_cache.move_to_end(key)
                report = getattr(self.context, "report", None)
                if report:
                    report(
                        "cached",
                        "Busca e detalhes do álbum reutilizados nesta execução.",
                    )
                return cached[1]
            releases = self.discogs_album_search(track)
            self.discogs_search_cache[key] = (time.monotonic(), releases)
            if len(self.discogs_search_cache) > 256:
                self.discogs_search_cache.popitem(last=False)
            return releases

    def discogs_album_search(self, track):
        data = (
            self.request(
                "https://api.discogs.com/database/search",
                {
                    "type": "release",
                    "artist": track.artists[0]["name"],
                    "release_title": track.album,
                    "per_page": 5,
                    "page": 1,
                },
            )
            or {}
        )
        if not isinstance(data.get("results"), list):
            raise SourceError(
                "invalid_response", "Discogs devolveu uma busca incompatível."
            )
        identities = list(
            dict.fromkeys(
                item["id"]
                for item in data["results"][:5]
                if isinstance(item, dict)
                and item.get("type") == "release"
                and type(item.get("id")) is int
                and item["id"] > 0
            )
        )
        releases = []
        for identity in identities:
            data = self.discogs_release(identity)
            if data:
                releases.append(data)
        return releases

    def lastfm(self, track):
        if self.settings.lastfm_mode == "web":
            from app.lastfm_web import LastfmWeb

            if not track.title or not track.artists:
                return {
                    "matched": False,
                    "reason": "Título ou créditos ausentes.",
                }, "https://www.last.fm"
            report = getattr(self.context, "report", None) or (
                lambda state, message: None
            )
            if self.lastfm_browser is None:
                self.lastfm_browser = LastfmWeb(
                    self.settings.lastfm_browser_channel,
                    self.cancel_event,
                    self.provider_events["lastfm"],
                    self.gates["www.last.fm"],
                    headless=self.settings.lastfm_browser_headless,
                )
            if not hasattr(self.context, "metadata"):
                self.context.metadata = {}
            self.context.metadata["method"] = "public_page"
            return self.lastfm_browser.read(track, self.context.metadata, report)
        if self.settings.lastfm_mode != "api":
            raise SourceError("configuration", "LASTFM_MODE deve ser api ou web.")
        if not self.settings.lastfm_key:
            raise SourceError(
                "configuration",
                "Configure LASTFM_API_KEY para consultar tags por faixa.",
            )
        artist = track.artists[0]["name"] if track.artists else ""
        data = (
            self.request(
                "https://ws.audioscrobbler.com/2.0/",
                {
                    "method": "track.getInfo",
                    "artist": artist,
                    "track": track.title,
                    "api_key": self.settings.lastfm_key,
                    "format": "json",
                    "autocorrect": 0,
                },
            )
            or {}
        )
        item = data.get("track", {})
        duration = int(item.get("duration", 0) or 0) or None
        matched = same_recording(
            track,
            item.get("name", ""),
            [item.get("artist", {}).get("name", "")],
            duration,
        )
        tags = (
            [tag["name"] for tag in item.get("toptags", {}).get("tag", [])]
            if matched
            else []
        )
        url = f"https://www.last.fm/music/{quote(artist, safe='')}/_/{quote(track.title, safe='')}"
        return {
            "matched": matched,
            "tags": tags,
            "reason": "Evidência consultada por faixa.",
        }, url

    def lrclib(
        self, track, *, record_id=None, fallback_only=False, previous_query_version=""
    ):
        artist = track.artists[0]["name"] if track.artists else ""
        params = {"artist_name": artist, "track_name": track.title}
        if track.album:
            params["album_name"] = track.album
        if track.duration_ms:
            params["duration"] = track.duration_ms / 1000
        if not artist or not track.title:
            return {
                "matched": False,
                "query_version": LRCLIB_QUERY_VERSION,
                "reason": "Título ou créditos ausentes.",
            }, "https://lrclib.net"
        item = (
            self.request(f"https://lrclib.net/api/get/{record_id}")
            if not fallback_only and type(record_id) is int and record_id > 0
            else None
        )
        if (
            item is not None
            and choose_lyrics(track, [item], allow_primary_credit=True) is None
        ):
            item = None
        if not fallback_only and item is None and track.album and track.duration_ms:
            item = self.request("https://lrclib.net/api/get", params)
        url = "https://lrclib.net"
        strategy = "record_lookup" if not fallback_only else "no_query"
        candidates = [item] if item else []
        selected = choose_lyrics(track, candidates, allow_primary_credit=True)
        if selected is None and not fallback_only:
            strategy = "track_and_artist"
            candidates = (
                self.request(
                    "https://lrclib.net/api/search",
                    {"artist_name": artist, "track_name": track.title},
                    collection=True,
                )
                or []
            )
            selected = choose_lyrics(track, candidates, allow_primary_credit=True)
        alternatives = lyrics_fallback_queries(
            track, previous_query_version if fallback_only else ""
        )
        for alternative_strategy, query_params in alternatives:
            if selected is not None:
                break
            strategy = alternative_strategy
            report = getattr(self.context, "report", None)
            if report:
                report(
                    "fallback",
                    (
                        "Buscando candidatos por título; os critérios de gravação permanecem obrigatórios."
                        if strategy == "title_search"
                        else "Buscando candidatos por título e crédito normalizados."
                    ),
                )
            candidates = (
                self.request(
                    "https://lrclib.net/api/search", query_params, collection=True
                )
                or []
            )
            selected = choose_lyrics(track, candidates, allow_primary_credit=True)
        if selected is None:
            return {
                "matched": False,
                "query_version": LRCLIB_QUERY_VERSION,
                "query_strategy": strategy,
                "reason": "Letra ausente ou identidade e versão ambíguas após as buscas.",
            }, url
        item = selected
        identity_method = (
            "full_credit"
            if same_recording(
                track,
                item.get("trackName", ""),
                [item.get("artistName", "")],
                (
                    round(item["duration"] * 1000)
                    if type(item.get("duration")) in (int, float)
                    and item["duration"] > 0
                    else None
                ),
            )
            else "exact_album_duration_primary_credit"
        )
        instrumental = item.get("instrumental") is True
        text = item.get("plainLyrics") or item.get("syncedLyrics") or ""
        if instrumental and text.strip():
            return {
                "matched": True,
                "conflict": True,
                "query_version": LRCLIB_QUERY_VERSION,
                "query_strategy": strategy,
                "record_id": item.get("id"),
                "identity_method": identity_method,
                "reason": "A fonte indicou instrumental e também forneceu letra.",
            }, url
        analysis = (
            {
                "language": "zxx",
                "instrumental": True,
                "language_analysis_version": LANGUAGE_ANALYSIS_VERSION,
            }
            if instrumental
            else analyze_lyrics(text)
        )
        return {
            "matched": True,
            **analysis,
            "record_id": item.get("id"),
            "query_version": LRCLIB_QUERY_VERSION,
            "query_strategy": strategy,
            "identity_method": identity_method,
        }, url
