"""Genius oficial: busca e idioma explícito da música, sem scraping de letras."""

from urllib.parse import urlsplit
from sqlalchemy import select
from app.evidence import SourceError, fresh, save_result
from app.jobs import SourceStopped, check_stop
from app.language_decisions import apply_language, unresolved_query
from app.lyric_document import language_code
from app.lyric_identity import identity_rule, song_title
from app.models import Evidence, Track, utcnow
from app.track_data import recording_key

PROVIDER = "genius_language"
VERSION = "genius-metadata-language-1"
BASE = "https://api.genius.com"


def completed(track, evidence):
    return bool(
        evidence
        and fresh(evidence, track=track)
        and evidence.payload.get("_identity") == recording_key(track)
        and evidence.payload.get("genius_version") == VERSION
    )


def pending(session):
    saved = {
        e.track_uri: e
        for e in session.scalars(select(Evidence).where(Evidence.provider == PROVIDER))
    }
    return [
        t
        for t in session.scalars(unresolved_query())
        if not completed(t, saved.get(t.uri))
    ]


def response_body(data):
    if not isinstance(data, dict) or not isinstance(data.get("meta"), dict):
        raise SourceError(
            "invalid_response", "Genius retornou um envelope de metadados incompatível."
        )
    status = data["meta"].get("status")
    if type(status) is not int:
        raise SourceError(
            "invalid_response", "Genius retornou um status de metadados incompatível."
        )
    if status in {401, 403}:
        raise SourceError(
            "authorization", "Genius rejeitou o token. Confira GENIUS_ACCESS_TOKEN."
        )
    if status == 429:
        raise SourceError(
            "rate_limit", "Genius limitou as consultas; retome depois da espera."
        )
    if status != 200 or not isinstance(data.get("response"), dict):
        raise SourceError("invalid_response", "Genius não retornou metadados válidos.")
    return data["response"]


def source_identity(track, song):
    if not isinstance(song, dict):
        return ""
    primary = song.get("primary_artist")
    if not isinstance(primary, dict) or not isinstance(primary.get("name"), str):
        return ""
    title = song.get("title")
    if not isinstance(title, str):
        return ""
    return identity_rule(track, title, [primary["name"]], relaxed=True)


def song_url(song):
    value = song.get("url", "")
    if not isinstance(value, str):
        return ""
    try:
        parsed = urlsplit(value)
        if (
            parsed.scheme in {"https", "http"}
            and parsed.hostname == "genius.com"
            and not parsed.username
            and not parsed.password
            and parsed.port in {None, 443, 80}
            and not parsed.query
            and not parsed.fragment
        ):
            return "https://genius.com" + parsed.path
    except ValueError:
        pass
    return ""


def lookup(enricher, track):
    """Não segue URLs retornadas pela busca; só consulta os endpoints fixos da API."""
    if not enricher.settings.genius_access_token:
        raise SourceError("configuration", "Configure GENIUS_ACCESS_TOKEN no .env.")
    artist = track.artists[0].get("name", "") if track.artists else ""
    title = song_title(track.title)
    base = {
        "matched": False,
        "scope": "song",
        "method": "genius_metadata_api",
        "genius_version": VERSION,
    }
    if not title or not artist:
        return {**base, "reason": "Título ou artista principal ausente."}, ""
    data = response_body(
        enricher.request(BASE + "/search", {"q": title + " " + artist, "per_page": 25})
    )
    hits = data.get("hits")
    if not isinstance(hits, list):
        raise SourceError(
            "invalid_response", "Genius retornou uma lista de músicas incompatível."
        )
    candidates = {}
    for hit in hits:
        if not isinstance(hit, dict) or hit.get("type") != "song":
            continue
        song = hit.get("result")
        if not isinstance(song, dict):
            continue
        identity = song.get("id")
        if type(identity) is int and identity > 0 and source_identity(track, song):
            candidates[identity] = song
    if len(candidates) != 1:
        return {
            **base,
            "candidate_count": len(candidates),
            "reason": "Sem correspondência única de título e artista principal no Genius.",
        }, ""
    identity = next(iter(candidates))
    result = response_body(enricher.request(BASE + f"/songs/{identity}"))
    song = result.get("song")
    if (
        not isinstance(song, dict)
        or type(song.get("id")) is not int
        or song.get("id") != identity
        or not source_identity(track, song)
    ):
        raise SourceError(
            "invalid_response",
            "A identidade da música mudou entre busca e detalhe do Genius.",
        )
    # language só pode vir da própria música. Idioma do artista, interface,
    # descrição, título e disponibilidade de letras não são prova de idioma.
    raw_language = song.get("language")
    code = language_code(raw_language) if isinstance(raw_language, str) else None
    payload = {
        **base,
        "matched": True,
        "genius_song_id": identity,
        "source_title": song["title"],
        "source_artist": song["primary_artist"]["name"],
        "declared_language": raw_language if isinstance(raw_language, str) else None,
        "matching_rule": "title_primary_artist",
        "verification_method": "explicit_song_language_metadata",
        "reason": "Música encontrada no Genius, mas a API não informou um idioma utilizável.",
    }
    if code and code not in {"und", "mul"}:
        payload.update(
            language=code,
            requires_confirmation=True,
            reason="Idioma declarado pela API Genius, ainda candidato; conferir o texto ou outra evidência antes de aplicá-lo.",
        )
    return payload, song_url(song) or BASE + f"/songs/{identity}"


def lookup_genius_languages(service, job_id, uris):
    if not service.enricher.settings.genius_access_token:
        return {"state": "unconfigured", "selected": 0, "changed": 0, "failures": 0}
    with service.db.session() as session:
        tracks = list(session.scalars(unresolved_query().where(Track.uri.in_(uris))))
        saved = {
            e.track_uri: e
            for e in session.scalars(
                select(Evidence).where(
                    Evidence.provider == PROVIDER, Evidence.track_uri.in_(uris)
                )
            )
        }
    changed = failures = cached = matched = identified = 0
    state = "done"
    counter = service.execution.setdefault("providers", {}).setdefault(PROVIDER, {})
    counter.update(
        state="ready", total=len(tracks), done=0, errors=0, cached=0, skipped=0
    )
    for index, track in enumerate(tracks):
        check_stop(service.cancel_event)
        if completed(track, saved.get(track.uri)):
            cached += 1
            cached_payload = saved[track.uri].payload
            matched += bool(cached_payload.get("matched"))
            identified += cached_payload.get("language") not in {None, "und", "mul"}
            service.source_result(PROVIDER, "cached")
            continue
        key = f"{PROVIDER}:{track.uri}"
        service.progress(job_id, stage=f"Genius · {track.title} · {track.artist_names}")
        service.live_task(
            key,
            {
                "uri": track.uri,
                "title": track.title,
                "artists": track.artist_names,
                "provider": PROVIDER,
            },
        )
        report = lambda status, message: service.query_event(
            key, track, PROVIDER, status, message
        )
        service.enricher.context.report = report
        service.enricher.context.wait = lambda seconds, message: service.source_wait(
            PROVIDER, seconds, message
        )
        service.enricher.context.metadata = {}
        started_at = utcnow()
        error = None
        try:
            payload, url = lookup(service.enricher, track)
        except SourceError as exc:
            error, payload, url = exc, {}, ""
            failures += 1
        except SourceStopped:
            state = "paused"
            service.source_result(PROVIDER, "paused")
            break
        finally:
            service.source_trace(PROVIDER, service.enricher.context.metadata)
            service.live_task(key, None)
            service.enricher.context.report = service.enricher.context.wait = None
        with service.db.session() as session:
            save_result(
                session,
                track.uri,
                PROVIDER,
                "matched" if payload.get("matched") else "no_match",
                {**payload, "_identity": recording_key(track), "_schema": 2},
                url,
                job_id=job_id,
                started_at=started_at,
                metadata=service.enricher.context.metadata,
                error=error,
            )
            session.flush()
            current = session.get(Track, track.uri)
            changed += apply_language(
                session,
                current,
                list(
                    session.scalars(
                        select(Evidence).where(Evidence.track_uri == track.uri)
                    )
                ),
                strict=True,
            )
        matched += bool(payload.get("matched"))
        identified += payload.get("language") not in {None, "und", "mul"}
        service.source_result(PROVIDER, "error" if error else "done")
        report(
            "error" if error else "done",
            str(error) if error else payload.get("reason", "Consulta concluída."),
        )
        service.progress(job_id, processed=index + 1, failures=failures)
        if error and error.outcome in {"authorization", "configuration", "rate_limit"}:
            state = "paused"
            counter.update(state="paused", reason=str(error))
            break
    return {
        "state": state,
        "selected": len(tracks),
        "changed": changed,
        "matched": matched,
        "identified": identified,
        "cached": cached,
        "failures": failures,
    }
