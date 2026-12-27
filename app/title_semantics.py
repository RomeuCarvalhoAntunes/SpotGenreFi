"""Interpretação opcional de títulos em lotes; resultados derivados não vencem."""

import hashlib
import time
from sqlalchemy import select
from app.analysis import selected_tracks
from app.db import get_setting, set_setting
from app.evidence import SourceError
from app.jobs import check_stop
from app.language_decisions import unresolved_query
from app.language_llm_client import CodexLanguageClient
from app.models import SourceAttempt, Track

SEMANTIC_VERSION = "title-semantics-2"
BATCH_SIZE = 50


def cache_key(title):
    from app.title_language import clean_title

    text = clean_title(title).casefold()
    return (
        "title_semantics:"
        + SEMANTIC_VERSION
        + ":"
        + hashlib.sha256(text.encode()).hexdigest()
    )


def cached_title_result(session, title):
    from app.title_language import TITLE_RULE_VERSION, clean_title

    data = get_setting(session, cache_key(title))
    if not data or data.get("version") != SEMANTIC_VERSION:
        return None
    language = data.get("title_language")
    from app.domain import LANGUAGES

    if language not in LANGUAGES or language in {"und", "mul", "zxx", "pt-BR", "pt-PT"}:
        return None
    return {
        "rule_version": TITLE_RULE_VERSION,
        "inferred": True,
        "method": "title_text_semantics",
        "scope": "recording",
        "matched": True,
        "language": "pt-BR" if language == "pt" else language,
        "detected_title_language": language,
        "title_text_hash": hashlib.sha256(clean_title(title).encode()).hexdigest(),
        "semantic_version": SEMANTIC_VERSION,
        "semantic_model": data.get("model", ""),
        "semantic_cache_key": cache_key(title),
        "reason": "Idioma inferido pela interpretação do texto do título com ChatGPT; regra pessoal, sem usar artista, áudio ou letra. Resultado salvo e reutilizado.",
    }


def prepare_title_semantics(service, job_id, *, selection=None):
    from app.title_language import infer_title, clean_title

    cohort = service.execution.get("selection") if selection is None else selection
    with service.db.session() as session:
        allowed = (
            set(session.scalars(selected_tracks(select(Track.uri), cohort)))
            if cohort is not None
            else None
        )
        tracks = [
            t
            for t in session.scalars(unresolved_query())
            if allowed is None or t.uri in allowed
        ]
        pending = {}
        for track in tracks:
            from app.models import Evidence
            from app.language_resolution import resolve_language

            sources = list(
                session.scalars(select(Evidence).where(Evidence.track_uri == track.uri))
            )
            actual = resolve_language(track, sources, strict=True)
            if actual.conflict or actual.language != "und":
                continue
            key = cache_key(track.title)
            if not infer_title(track.title).get("matched") and not get_setting(
                session, key
            ):
                pending.setdefault(key, track)
        options = get_setting(session, "language_llm_options", {})
    if not pending:
        return
    # Sem conta autorizada, a regra local continua funcionando sem iniciar login.
    if not (service.codex_account.home / "auth.json").is_file():
        return
    status = {"evaluated": 0, "batches": 0, "requests": 0, "state": "running"}
    client = CodexLanguageClient(service.codex_account)
    entries = list(pending.items())
    try:
        for offset in range(0, len(entries), BATCH_SIZE):
            check_stop(service.cancel_event)
            batch = entries[offset : offset + BATCH_SIZE]
            titles = [
                {"id": key, "title": clean_title(track.title)} for key, track in batch
            ]
            service.progress(
                job_id,
                stage=f"Última etapa · interpretando {len(titles)} títulos em lote",
            )
            started = time.monotonic()
            result, metadata = client.classify_titles(
                titles,
                options.get("model", ""),
                options.get("effort", ""),
                service.cancel_event,
                service.enricher.provider_events["codex_language"],
                lambda state, message: None,
            )
            with service.db.session() as session:
                for key, track in batch:
                    set_setting(
                        session,
                        key,
                        {
                            "version": SEMANTIC_VERSION,
                            "title_language": result[key],
                            "model": metadata.get("model", options.get("model", "")),
                        },
                    )
                session.add(
                    SourceAttempt(
                        track_uri=batch[0][1].uri,
                        job_id=job_id,
                        provider="title_semantics",
                        outcome=(
                            "matched"
                            if any(x != "und" for x in result.values())
                            else "no_match"
                        ),
                        request_count=metadata.get("requests", 1),
                        duration_ms=round(1000 * (time.monotonic() - started)),
                        message=f"{len(batch)} títulos interpretados em lote, sem áudio ou letras.",
                    )
                )
            status["evaluated"] += len(batch)
            status["batches"] += 1
            status["requests"] += metadata.get("requests", 1)
        status["state"] = "done"
    except SourceError as error:
        status.update(state="paused", outcome=error.outcome, reason=str(error))
    finally:
        with service.progress_lock:
            service.execution["title_semantics"] = status
            service._publish_execution()
