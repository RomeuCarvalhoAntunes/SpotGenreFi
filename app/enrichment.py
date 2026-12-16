"""Consultas por gravação. Letras permanecem somente na memória da análise."""

from collections import Counter, OrderedDict
from functools import lru_cache
import re
import time
import threading
from urllib.parse import urlparse
from urllib.parse import quote

import httpx

from app.taxonomy import normalize
from app.jobs import RequestGate, check_stop
from app.evidence import SourceError
from app.providers import PROVIDERS, LISTENBRAINZ_BATCH_SIZE, PROVIDER_HOSTS
from app.models import utcnow
from app.retry import retry_after_seconds, retry_delay


@lru_cache(maxsize=1)
def language_detector():
    from lingua import LanguageDetectorBuilder

    return LanguageDetectorBuilder.from_all_languages().with_low_accuracy_mode().build()


def analyze_lyrics(text):
    text = re.sub(r"\[[^\]]*\]", "", text)
    if len(text.split()) < 8:
        return {
            "language": "und",
            "reason": "Letra curta para identificação confiável.",
        }
    counts = Counter()
    for result in language_detector().detect_multiple_languages_of(text):
        counts[result.language.iso_code_639_1.name.lower()] += result.word_count
    if not counts:
        return {"language": "und"}
    winner, count = counts.most_common(1)[0]
    total = sum(counts.values())
    language = winner if count / total > 0.5 else "mul"
    # O identificador reconhece português; a variante brasileira requer evidência explícita.
    return {
        "language": language,
        "languages": dict(counts),
        "dominant_share": round(count / total, 3),
    }


def words(value):
    return re.sub(r"[^a-z0-9]+", " ", normalize(value)).strip()


def artist_words(value):
    return re.sub(r"(?<=\S)\s+(?:and|e|y)\s+(?=\S)", " ", words(value))


def title_identity(title):
    # Créditos no final podem mudar de campo entre serviços. O nome da versão fica.
    match = re.search(
        r"\s*[\[(\-]?\s*\b(?:feat\.?|ft\.?|featuring)\s+(.+?)[\])]?$", title, re.I
    )
    return words(title[: match.start()] if match else title), words(
        match[1]
    ) if match else ""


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


def choose_lyrics(track, records):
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
        if same_recording(
            track, item.get("trackName", ""), [item.get("artistName", "")], duration
        ):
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


def decode_reply(provider, status, data, collection=False):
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
        raise SourceError(
            "unavailable", "A fonte está temporariamente indisponível.", status
        )
    if status != 200 or not isinstance(data, list if collection else dict):
        raise SourceError(
            "invalid_response",
            "A fonte devolveu uma resposta incompatível com a consulta.",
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
            },
        )
        self.cancel_event = threading.Event()
        self.context = threading.local()
        self.provider_events = {name: threading.Event() for name in PROVIDERS}
        self.gates = {
            "musicbrainz.org": RequestGate(1.1),
            "ws.audioscrobbler.com": RequestGate(0.5),
            "lrclib.net": RequestGate(0.25),
            "api.listenbrainz.org": RequestGate(1.1),
            "api.discogs.com": RequestGate(1.1),
        }
        self.discogs_cache = OrderedDict()
        self.discogs_search_cache = OrderedDict()
        self.discogs_lock = threading.RLock()
        self.failure_lock = threading.Lock()
        self.unavailable_counts = {}
        self.blocked_counts = {}
        self.lastfm_browser = None
        self.gates["www.last.fm"] = RequestGate(5)

    def close_browser(self):
        if self.lastfm_browser is not None:
            try:
                self.lastfm_browser.close()
            finally:
                self.lastfm_browser = None

    def reset_sources(self):
        for event in self.provider_events.values():
            event.clear()
        with self.failure_lock:
            self.unavailable_counts.clear()
            self.blocked_counts.clear()

    def recovered(self, provider):
        with self.failure_lock:
            self.unavailable_counts.pop(provider, None)
            self.blocked_counts.pop(provider, None)

    def blocked_request(self, provider):
        with self.failure_lock:
            count = self.blocked_counts.get(provider, 0) + 1
            self.blocked_counts[provider] = count
        delay = 30 * count
        self.gates["www.last.fm"].defer(delay)
        return count, delay

    def unavailable(self, provider, retry_after=None):
        """Um 503 esgotado não desativa toda a fonte na primeira faixa."""
        with self.failure_lock:
            count = self.unavailable_counts.get(provider, 0) + 1
            self.unavailable_counts[provider] = count
        delay = max(min(120, 30 * count), retry_after or 0)
        host = (
            "www.last.fm"
            if provider == "lastfm" and self.settings.lastfm_mode == "web"
            else PROVIDER_HOSTS[provider]
        )
        self.gates[host].defer(delay)
        return count, delay

    def request(self, url, params=None, collection=False):
        host = urlparse(url).hostname
        gate = self.gates[host]
        provider = next(
            name for name, domain in PROVIDER_HOSTS.items() if domain == host
        )
        for attempt in range(3):
            report = getattr(self.context, "report", None) or (
                lambda state, message: None
            )
            gate.wait(self.cancel_event, self.provider_events[provider], report)
            report("request", f"GET {host}{urlparse(url).path}")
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
                response = self.http.get(url, params=params, headers=headers)
            except httpx.HTTPError:
                if provider == "musicbrainz":
                    gate.penalize()
                if attempt == 2:
                    raise SourceError(
                        "unavailable",
                        "Falha de comunicação com a fonte; retome para tentar novamente.",
                    ) from None
                report("retry", "Falha de comunicação. Preparando nova tentativa.")
                gate.defer(retry_delay(provider, attempt))
                continue
            metadata["http_status"] = response.status_code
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
                    provider, response.status_code, data, collection=collection
                )
                if provider == "musicbrainz":
                    gate.recovered()
                return reply
            except SourceError as error:
                if provider == "musicbrainz" and error.outcome in {
                    "rate_limit",
                    "unavailable",
                }:
                    gate.penalize()
                error.retry_after = retry_after_seconds(
                    response.headers.get("Retry-After")
                )
                if error.outcome not in {"rate_limit", "unavailable"} or attempt == 2:
                    raise
                delay = retry_delay(
                    provider, attempt, response.headers.get("Retry-After")
                )
                gate.defer(delay)
                waiter = getattr(self.context, "wait", None)
                if waiter:
                    waiter(delay, str(error))
                if delay > 60:
                    raise error
                report("waiting", f"{str(error)} Nova tentativa em {delay:.0f}s.")
        raise SourceError("unavailable", "Fonte indisponível.")

    def musicbrainz(self, track):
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
        queries = (
            [f"isrc:{track.isrc}"]
            if re.fullmatch(r"[A-Za-z0-9]{12}", track.isrc or "")
            else []
        ) + [text_query]
        recording = None
        for query in queries:
            data = (
                self.request(
                    "https://musicbrainz.org/ws/2/recording",
                    {"query": query, "fmt": "json", "limit": 25},
                )
                or {}
            )
            if not isinstance(data.get("recordings"), list):
                raise SourceError(
                    "invalid_response",
                    "MusicBrainz devolveu uma lista de gravações incompatível.",
                )
            recording = choose_recording(track, data["recordings"])
            if recording:
                break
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
                {"inc": "tags+genres+isrcs", "fmt": "json"},
            )
            or {}
        )
        if details.get("id") != identity:
            raise SourceError(
                "invalid_response", "MusicBrainz devolveu outra identidade de gravação."
            )
        tags = sorted(
            {
                tag["name"]
                for entry in (recording, details)
                for field in ("tags", "genres")
                for tag in entry.get(field, [])
                if isinstance(tag, dict)
                and isinstance(tag.get("name"), str)
                and tag.get("count", 0) > 0
            }
        )
        return {
            "matched": True,
            "scope": "recording",
            "source_family": "musicbrainz",
            "tags": tags,
            "recording_date": details.get("first-release-date")
            or recording.get("first-release-date", ""),
            "recording_id": identity,
        }, "https://musicbrainz.org/recording/" + identity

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
                {"recording_mbids": ",".join(identities), "inc": "tag"},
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

    def discogs_release(self, identity):
        # A trava evita consultas duplicadas do mesmo lançamento entre workers.
        with self.discogs_lock:
            check_stop(self.cancel_event)
            if self.provider_events["discogs"].is_set():
                from app.jobs import SourceStopped

                raise SourceStopped()
            cached = self.discogs_cache.get(identity)
            if cached and time.monotonic() - cached[0] < 21600:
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
            if cached and time.monotonic() - cached[0] < 21600:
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

    def lrclib(self, track):
        artist = track.artists[0]["name"] if track.artists else ""
        params = {"artist_name": artist, "track_name": track.title}
        if track.album:
            params["album_name"] = track.album
        if track.duration_ms:
            params["duration"] = track.duration_ms / 1000
        if not artist or not track.title:
            return {
                "matched": False,
                "reason": "Título ou créditos ausentes.",
            }, "https://lrclib.net"
        item = (
            self.request("https://lrclib.net/api/get", params)
            if track.album and track.duration_ms
            else None
        )
        url = "https://lrclib.net"
        candidates = [item] if item else []
        selected = choose_lyrics(track, candidates)
        if selected is None:
            candidates = (
                self.request(
                    "https://lrclib.net/api/search",
                    {"artist_name": artist, "track_name": track.title},
                    collection=True,
                )
                or []
            )
            selected = choose_lyrics(track, candidates)
        if selected is None:
            return {
                "matched": False,
                "reason": "Letra ausente ou identidade e versão ambíguas após as buscas.",
            }, url
        item = selected
        instrumental = item.get("instrumental") is True
        text = item.get("plainLyrics") or item.get("syncedLyrics") or ""
        if instrumental and text.strip():
            return {
                "matched": True,
                "conflict": True,
                "reason": "A fonte indicou instrumental e também forneceu letra.",
            }, url
        analysis = (
            {"language": "zxx", "instrumental": True}
            if instrumental
            else analyze_lyrics(text)
        )
        return {"matched": True, **analysis, "record_id": item.get("id")}, url
