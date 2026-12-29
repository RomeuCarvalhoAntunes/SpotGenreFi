"""Persistência de idiomas sem reclassificar gêneros ou consultar serviços."""

from collections import Counter
import hashlib
import json

from sqlalchemy import select

from app.language_resolution import LanguageResolution, resolve_language
from app.models import CatalogDecision, Evidence, LanguageDecision, Track, utcnow
from app.track_data import recording_key

LANGUAGE_WORKFLOW_VERSION = "languages-3"
STATE_LABELS = {
    "automatic": "Identificado automaticamente",
    "personal": "Regra pessoal",
    "manual": "Confirmado por você",
    "preserved": "Resultado anterior preservado",
    "conflict": "Evidências divergentes",
    "pending": "Não determinado",
}


def completion_version():
    from app.language_detection import LANGUAGE_ANALYSIS_VERSION
    from app.language_metadata import METADATA_LANGUAGE_VERSION
    from app.wikidata_languages import WIKIDATA_LANGUAGE_VERSION
    from app.providers import LRCLIB_QUERY_VERSION

    return ":".join(
        (
            LANGUAGE_WORKFLOW_VERSION,
            LANGUAGE_ANALYSIS_VERSION,
            METADATA_LANGUAGE_VERSION,
            WIKIDATA_LANGUAGE_VERSION,
            LRCLIB_QUERY_VERSION,
        )
    )


def evidence_hash(evidence):
    ignored = {"source_fetched_at", "language_metadata_fetched_at"}
    values = [
        {
            "provider": item.provider,
            "payload": {k: v for k, v in item.payload.items() if k not in ignored},
            "error": item.error,
        }
        for item in evidence
    ]
    raw = json.dumps(sorted(values, key=lambda x: x["provider"]), sort_keys=True)
    return hashlib.sha256(raw.encode()).hexdigest()


def persisted_resolution(session, track):
    item = session.get(LanguageDecision, track.uri)
    if (
        item
        and item.identity == recording_key(track)
        and item.language not in {"und", "mul"}
        and item.state not in {"pending", "conflict"}
    ):
        return LanguageResolution(
            item.language,
            tuple(item.candidates),
            item.origin,
            inferred=item.state == "personal",
        )
    return None


def apply_language(
    session, track, evidence, *, complete=None, strict=False, manual=None
):
    """Conhecidos são preservados; somente uma ação manual pode substituí-los."""
    result = resolve_language(track, evidence, strict=strict)
    if manual is not None:
        track.manual_language = manual
        result = LanguageResolution(manual, (manual,), "Confirmado por você")
    if track.manual_language or track.status == "confirmed":
        code = track.manual_language or track.language
        result = LanguageResolution(code, (code,), "Confirmado por você")
        state = "manual"
    elif track.language not in {"und", "mul"} and result.language != track.language:
        result = LanguageResolution(
            track.language,
            (track.language,),
            "Resultado anterior preservado; consulte as evidências",
        )
        state = "preserved"
    else:
        state = (
            "conflict"
            if result.conflict
            else (
                "pending"
                if result.language in {"und", "mul"}
                else "personal" if result.inferred else "automatic"
            )
        )
    before = track.language
    track.language = result.language
    saved = session.get(CatalogDecision, track.uri)
    if saved and saved.result.get("language") != track.language:
        # O snapshot de gênero não pode restaurar o idioma anterior.
        saved.result = {**saved.result, "language": track.language}
    if saved and manual is not None:
        saved.manual_language = track.manual_language
    item = session.get(LanguageDecision, track.uri)
    if item is None:
        item = LanguageDecision(track_uri=track.uri)
        session.add(item)
    values = {
        "identity": recording_key(track),
        "language": result.language,
        "state": state,
        "origin": result.origin,
        "candidates": list(result.candidates),
        "input_hash": evidence_hash(evidence),
        "rules_version": LANGUAGE_WORKFLOW_VERSION,
        "completed_version": (
            completion_version()
            if complete is True
            else "" if complete is False else item.completed_version or ""
        ),
    }
    changed = any(getattr(item, k) != v for k, v in values.items())
    if changed:
        for key, value in values.items():
            setattr(item, key, value)
        item.updated_at = utcnow()
    return before != track.language


def unresolved_query():
    return (
        select(Track)
        .where(
            Track.language.in_(["und", "mul"]),
            Track.manual_language == "",
            Track.status != "confirmed",
            Track.local.is_(False),
            ~Track.uri.startswith("spotify:local:"),
        )
        .order_by(Track.uri)
    )


def pending_work(session, *, genius_enabled=False):
    current_version = completion_version()
    decisions = {x.track_uri: x for x in session.scalars(select(LanguageDecision))}
    evidence = {}
    for item in session.scalars(select(Evidence)):
        evidence.setdefault(item.track_uri, []).append(item)
    from app.genius_language import completed as genius_completed

    return [
        track
        for track in session.scalars(unresolved_query())
        if (
            genius_enabled
            and not genius_completed(
                track,
                next(
                    (
                        e
                        for e in evidence.get(track.uri, [])
                        if e.provider == "genius_language"
                    ),
                    None,
                ),
            )
        )
        or not (
            (decision := decisions.get(track.uri))
            and decision.identity == recording_key(track)
            and decision.completed_version == current_version
            and decision.input_hash == evidence_hash(evidence.get(track.uri, []))
        )
    ]


def language_summary(session, *, include_local=True, selection=None):
    from app.analysis import selected_tracks

    query = selected_tracks(select(Track), selection)
    if not include_local:
        query = query.where(
            Track.local.is_(False), ~Track.uri.startswith("spotify:local:")
        )
    tracks = list(session.scalars(query))
    decisions = {x.track_uri: x for x in session.scalars(select(LanguageDecision))}
    counts = Counter()
    for track in tracks:
        item = decisions.get(track.uri)
        if track.manual_language or track.status == "confirmed":
            state = "manual"
        elif track.language in {"und", "mul"}:
            state = "conflict" if item and item.state == "conflict" else "pending"
        else:
            state = item.state if item and item.state in STATE_LABELS else "preserved"
        counts[state] += 1
    return {
        "total": len(tracks),
        "identified": sum(t.language not in {"und", "mul"} for t in tracks),
        "languages": dict(Counter(t.language for t in tracks)),
        "states": dict(counts),
    }


def backfill_provenance(session):
    """Recupere procedência de rótulos existentes sem alterar nenhum idioma."""
    decisions = {x.track_uri: x for x in session.scalars(select(LanguageDecision))}
    by_track = {}
    for item in session.scalars(select(Evidence)):
        by_track.setdefault(item.track_uri, []).append(item)
    for track in session.scalars(select(Track)):
        if track.language in {"und", "mul"}:
            continue
        evidence = by_track.get(track.uri, [])
        resolved = resolve_language(track, evidence)
        item = decisions.get(track.uri)
        if item is None:
            item = LanguageDecision(track_uri=track.uri)
            session.add(item)
        item.identity, item.language = recording_key(track), track.language
        item.input_hash, item.rules_version = evidence_hash(evidence), "legacy"
        if (track.manual_language and track.manual_language == track.language) or (
            track.status == "confirmed" and not track.manual_language
        ):
            item.state, item.origin = "manual", "Confirmado por você"
        elif not track.manual_language and resolved.language == track.language:
            item.state = "personal" if resolved.inferred else "automatic"
            item.origin = resolved.origin
        else:
            item.state, item.origin = (
                "preserved",
                "Resultado anterior preservado; consulte as evidências",
            )
        item.candidates = [track.language]
