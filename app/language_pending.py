"""Diagnóstico das pendências de idioma; sem consultas ou alterações no catálogo."""

from collections import Counter, defaultdict

from sqlalchemy import select

from app.evidence import fresh
from app.language_resolution import resolve_language
from app.models import Evidence

PENDING_REASONS = {
    "candidate": "Idioma candidato; falta conferir evidência da música",
    "no_match": "Sem letra correspondente à gravação",
    "no_dominant": "Sem idioma predominante seguro",
    "insufficient": "Texto insuficiente para identificação",
    "conflict": "Evidências de idioma divergentes",
    "source_pending": "Evidência ausente ou consulta com falha",
    "preserved": "Idioma preservado precisa de revisão",
}


def pending_language_reasons(session, tracks):
    if not tracks:
        return {}, {}
    by_track = defaultdict(list)
    for item in session.scalars(
        select(Evidence).where(Evidence.track_uri.in_([t.uri for t in tracks]))
    ):
        by_track[item.track_uri].append(item)
    reasons = {}
    for track in tracks:
        items = by_track[track.uri]
        source = next((e for e in items if e.provider == "lrclib"), None)
        resolved = resolve_language(track, items)
        if resolved.conflict:
            key = "conflict"
        elif (
            resolved.language not in {"und", "mul"}
            and resolved.language != track.language
        ):
            key = "preserved"
        elif resolved.candidates and resolved.language == "und":
            key = "candidate"
        elif not source or not fresh(source, track=track):
            key = "source_pending"
        elif not source.payload.get("matched"):
            key = "no_match"
        elif source.payload.get("conflict"):
            key = "conflict"
        elif source.payload.get("language") == "mul":
            key = "no_dominant"
        else:
            key = "insufficient"
        reasons[track.uri] = key
    return reasons, dict(Counter(reasons.values()))
