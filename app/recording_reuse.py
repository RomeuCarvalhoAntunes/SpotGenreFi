"""Reaproveitamento local de idioma para a mesma gravação em URIs distintas."""

from collections import defaultdict
from copy import deepcopy
import re

from sqlalchemy import select

from app.enrichment import same_recording
from app.evidence import fresh, save_result
from app.language_detection import LANGUAGE_ANALYSIS_VERSION
from app.models import Evidence, Track
from app.track_data import recording_key

LANGUAGE_FIELDS = (
    "matched",
    "language",
    "languages",
    "dominant_share",
    "instrumental",
    "record_id",
    "language_analysis_version",
    "analysis_method",
    "analyzed_words",
    "unresolved_words",
    "analysis_blocks",
    "detector_confidence",
    "query_version",
)


def reuse_verified_languages(session, query):
    targets = list(session.scalars(query))
    if not targets:
        return 0
    sources = {
        e.track_uri: e
        for e in session.scalars(select(Evidence).where(Evidence.provider == "lrclib"))
    }
    recordings = defaultdict(list)
    for track in session.scalars(select(Track)):
        evidence = sources.get(track.uri)
        payload = evidence.payload if evidence else {}
        if (
            evidence
            and re.fullmatch(r"[A-Za-z]{2}[A-Za-z0-9]{3}[0-9]{7}", track.isrc or "")
            and track.duration_ms > 0
            and fresh(evidence, track=track)
        ):
            if (
                payload.get("matched")
                and not payload.get("conflict")
                and payload.get("language") not in {None, "und", "mul"}
                and payload.get("language_analysis_version")
                == LANGUAGE_ANALYSIS_VERSION
                and type(payload.get("record_id")) is int
                and payload["record_id"] > 0
                and (
                    not track.manual_language
                    or track.manual_language == payload["language"]
                )
            ):
                recordings[track.isrc.upper()].append(track)
    reused = 0
    for track in targets:
        if (
            track.status == "confirmed"
            or track.language not in {"und", "mul"}
            or track.manual_language
            or track.duration_ms <= 0
        ):
            continue
        current = sources.get(track.uri)
        if current and (
            current.payload.get("conflict")
            or (
                fresh(current, track=track)
                and current.payload.get("matched")
                and current.payload.get("language") not in {None, "und", "mul"}
            )
        ):
            continue
        matches = [
            other
            for other in recordings.get(track.isrc.upper(), [])
            if other.uri != track.uri
            and same_recording(
                track,
                other.title,
                [a["name"] for a in other.artists],
                other.duration_ms,
            )
            and same_recording(
                other,
                track.title,
                [a["name"] for a in track.artists],
                track.duration_ms,
            )
        ]
        if (
            not matches
            or len({sources[t.uri].payload["language"] for t in matches}) != 1
        ):
            continue
        original = min(
            matches, key=lambda t: (sources[t.uri].payload["record_id"], t.uri)
        )
        source = sources[original.uri]
        payload = deepcopy(
            {
                key: source.payload[key]
                for key in LANGUAGE_FIELDS
                if key in source.payload
            }
        )
        payload.update(
            _identity=recording_key(track),
            _schema=2,
            _album=track.album,
            scope="recording",
            recording_match=True,
            identity_method="same_verified_isrc",
            reused_recording=recording_key(original),
            source_fetched_at=source.payload.get("source_fetched_at")
            or source.fetched_at,
            reason="Idioma reaproveitado de registro LRCLIB da mesma gravação: ISRC, título, versão, créditos e duração verificados; sem nova consulta.",
        )
        attempt = save_result(
            session,
            track.uri,
            "lrclib",
            "matched",
            payload,
            source.url,
            metadata={"requests": 0},
        )
        attempt.message = (
            "LRCLIB reutilizado da mesma gravação verificada; sem nova consulta."
        )
        item = session.scalar(
            select(Evidence).where(
                Evidence.track_uri == track.uri, Evidence.provider == "lrclib"
            )
        )
        item.fetched_at = source.fetched_at
        reused += 1
    return reused
