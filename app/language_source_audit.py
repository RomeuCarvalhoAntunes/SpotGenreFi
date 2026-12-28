"""Cobertura por fonte isolada no catálogo; leitura local, sem novas consultas."""

from collections import defaultdict
from types import SimpleNamespace
from sqlalchemy import select
from app.evidence import fresh
from app.language_resolution import resolve_language
from app.models import Track, Evidence

SOURCES = (
    ("lrclib", "LRCLIB · detector local", ("lrclib",)),
    ("musicbrainz", "MusicBrainz", ("musicbrainz",)),
    ("wikidata", "Wikidata", ("wikidata", "wikidata_direct")),
    ("genius", "Genius · API e scraping", ("genius_language", "genius_web")),
    ("vagalume", "Vagalume", ("vagalume_language",)),
    ("spotify_index", "Índice público por Spotify ID", ("spotify_id_language",)),
)


def source_coverage(session):
    tracks = list(
        session.scalars(
            select(Track).where(
                Track.local.is_(False), ~Track.uri.startswith("spotify:local:")
            )
        )
    )
    saved = defaultdict(list)
    for item in session.scalars(select(Evidence)):
        saved[item.track_uri].append(item)
    rows = []
    for key, label, providers in SOURCES:
        row = {
            "key": key,
            "name": label,
            "total": len(tracks),
            "consulted": 0,
            "usable": 0,
            "matched": 0,
            "identified": 0,
            "current_rules_identified": 0,
            "inferred": 0,
            "errors": 0,
        }
        for track in tracks:
            evidence = [e for e in saved[track.uri] if e.provider in providers]
            row["consulted"] += bool(evidence)
            row["errors"] += bool(evidence) and all(e.error for e in evidence)
            valid = [e for e in evidence if fresh(e, track=track)]
            row["usable"] += bool(valid)
            row["matched"] += any(e.payload.get("matched") for e in valid)
            # As confirmações do usuário e decisões das outras fontes não entram.
            isolated = SimpleNamespace(
                uri=track.uri,
                title=track.title,
                artists=track.artists,
                duration_ms=track.duration_ms,
                isrc=track.isrc,
                album=track.album,
                manual_language="",
            )
            result = resolve_language(isolated, valid, strict=False)
            current = resolve_language(isolated, valid, strict=True)
            row["current_rules_identified"] += current.language not in {"und", "mul"}
            known = result.language not in {"und", "mul"}
            row["identified"] += known
            row["inferred"] += known and result.inferred
        row["coverage"] = (
            round(100 * row["identified"] / len(tracks), 2) if tracks else 0
        )
        rows.append(row)
    return {
        "total": len(tracks),
        "basis": "cached_source_evidence",
        "sources": sorted(rows, key=lambda r: (-r["identified"], r["key"])),
    }
