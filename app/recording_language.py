"""Idioma explícito por Spotify ID e ISRC; nunca pelo idioma da página."""

import re
from sqlalchemy import select
from app.evidence import SourceError, fresh, save_result
from app.jobs import check_stop
from app.language_decisions import apply_language, unresolved_query
from app.language_llm_sources import LanguageSourceVerifier
from app.models import Evidence, Track
from app.track_data import recording_key

PROVIDER = "spotify_id_language"
VERSION = "spotify-id-language-1"


def lookup_recording_languages(service, job_id, uris):
    with service.db.session() as session:
        tracks = list(
            session.scalars(
                unresolved_query().where(
                    # IDs locais e faixas sem ISRC não permitem esta conferência.
                    Track.uri.in_(uris)
                )
            )
        )
        saved = {
            e.track_uri: e
            for e in session.scalars(
                select(Evidence).where(
                    Evidence.provider == PROVIDER, Evidence.track_uri.in_(uris)
                )
            )
        }
    verifier = LanguageSourceVerifier(
        service.enricher.provider_events["codex_language"], broad=True
    )
    changed = errors = cached = skipped = 0
    for index, track in enumerate(tracks):
        check_stop(service.cancel_event)
        old = saved.get(track.uri)
        if (
            old
            and fresh(old, track=track)
            and old.payload.get("lookup_version") == VERSION
        ):
            cached += 1
            continue
        if (
            not re.fullmatch(r"spotify:track:[A-Za-z0-9]{22}", track.uri)
            or not track.isrc
        ):
            skipped += 1
            continue
        # Três falhas desta identidade não geram um ciclo infinito a cada retomada.
        failures = (
            old.payload.get("lookup_failures", 0)
            if old
            and old.payload.get("_identity") == recording_key(track)
            and old.payload.get("lookup_version") == VERSION
            else 0
        )
        if failures >= 3:
            skipped += 1
            continue
        url = "https://spotify.checkleaked.cc/tracks/" + track.uri.rsplit(":", 1)[1]
        service.progress(
            job_id,
            stage=f"Idioma por Spotify ID · {track.title} · {track.artist_names}",
        )
        verifier.trace = {"requests": 0, "http_responses": {}}
        error = None
        task_key = f"{PROVIDER}:{track.uri}"
        service.live_task(
            task_key,
            {
                "uri": track.uri,
                "title": track.title,
                "artists": track.artist_names,
                "provider": PROVIDER,
            },
        )
        service.query_event(task_key, track, PROVIDER, "request", "GET " + url)
        try:
            proof = verifier.verify(track, url, service.cancel_event)
        except SourceError as exc:
            proof, error = None, exc
            errors += 1
        finally:
            service.live_task(task_key, None)
        if proof and (
            proof.get("verification_method") != "spotify_id_isrc_declared_language"
            or proof.get("source_isrc", "").upper() != track.isrc.upper()
        ):
            proof = None
        service.query_event(
            task_key,
            track,
            PROVIDER,
            "error" if error else "done",
            (
                str(error)
                if error
                else (
                    "Idioma por identificadores conferido."
                    if proof
                    else "Sem idioma explícito para esta gravação."
                )
            ),
        )
        payload = {
            **(proof or {}),
            "matched": bool(proof),
            "scope": "recording",
            "lookup_version": VERSION,
            "lookup_failures": failures + bool(error),
            "_identity": recording_key(track),
            "_schema": 2,
        }
        with service.db.session() as session:
            save_result(
                session,
                track.uri,
                PROVIDER,
                "matched" if proof else "no_match",
                payload,
                url,
                job_id=job_id,
                error=error,
                metadata={
                    "requests": verifier.trace.get("requests", 0),
                    "http_responses": verifier.trace.get("http_responses", {}),
                },
            )
            session.flush()
            if error:
                failed = session.scalar(
                    select(Evidence).where(
                        Evidence.track_uri == track.uri, Evidence.provider == PROVIDER
                    )
                )
                if not failed.payload.get("matched"):
                    failed.payload = payload
            current = session.get(type(track), track.uri)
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
        service.progress(job_id, processed=index + 1, failures=errors)
    return {
        "selected": len(tracks),
        "changed": changed,
        "failures": errors,
        "cached": cached,
        "skipped": skipped,
        "state": "done",
    }
