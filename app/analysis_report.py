"""Resumo agregado da sessão, sem títulos, artistas, letras ou credenciais."""

from collections import Counter
from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy import select

from app.analysis import selected_tracks
from app.db import get_setting
from app.domain import catalogued
from app.evidence import FAILURES, fresh
from app.models import Evidence, Genre, Job, SourceAttempt
from app.providers import recording_tags
from app.models import Track
from app.db import revision


def provider_row(counters=None):
    counters = counters or {}
    return {
        "outcomes": {},
        "http": dict(counters.get("http_responses", {})),
        "failed_steps": counters.get("failed_steps", 0),
        "final_http": {},
        "requests": 0,
        "reused": counters.get("cached", 0),
        "skipped": counters.get("skipped", 0),
        "recording_tags": 0,
        "album_context": 0,
        "artist_context": 0,
        "language_evidence": 0,
        "valid_evidence": 0,
        "state": counters.get("state"),
        "reason": counters.get("reason", ""),
    }


def build_report(session, job_id):
    job = session.get(Job, job_id)
    execution = get_setting(session, "job:" + job_id, {})
    tracks = list(
        session.scalars(selected_tracks(select(Track), execution.get("selection")))
    )
    by_uri = {track.uri: track for track in tracks}
    genres = {g.id: g for g in session.scalars(select(Genre))}
    version = revision(session)["taxonomy"]
    providers = {}
    for name, counters in execution.get("providers", {}).items():
        providers[name] = provider_row(counters)
    for attempt in session.scalars(
        select(SourceAttempt).where(SourceAttempt.job_id == job_id)
    ):
        row = providers.setdefault(attempt.provider, provider_row())
        row["requests"] = row.get("requests", 0) + attempt.request_count
        outcomes = row.setdefault("outcomes", {})
        outcomes[attempt.outcome] = outcomes.get(attempt.outcome, 0) + 1
        if attempt.http_status is not None:
            http = row.setdefault("final_http", {})
            http[str(attempt.http_status)] = http.get(str(attempt.http_status), 0) + 1
    for evidence in session.scalars(select(Evidence)):
        if evidence.provider not in providers or evidence.track_uri not in by_uri:
            continue
        if not evidence.payload.get("matched") or not fresh(
            evidence, track=by_uri[evidence.track_uri]
        ):
            continue
        row = providers[evidence.provider]
        row["valid_evidence"] += 1
        payload = evidence.payload
        row["recording_tags"] += bool(recording_tags(payload))
        row["album_context"] += payload.get("scope") == "release" and bool(
            payload.get("album_tags")
        )
        row["artist_context"] += payload.get("scope") == "artist" and bool(
            payload.get("artist_tags")
        )
        row["language_evidence"] += payload.get("language") not in {None, "und"}
    accepted = sum(catalogued(track, genres, version) for track in tracks)
    return {
        "job_id": job_id,
        "state": job.state,
        "generated_at": datetime.now(ZoneInfo("America/Sao_Paulo")).isoformat(
            timespec="seconds"
        ),
        "selected_tracks": len(tracks),
        "scheduled_tracks": job.total,
        "processed_tracks": job.processed,
        "accepted_tracks": accepted,
        "pending_tracks": len(tracks) - accepted,
        "classifications": dict(Counter(track.status for track in tracks)),
        "languages": dict(Counter(track.language for track in tracks)),
        "metadata_missing": {
            "title": sum(not track.title for track in tracks),
            "artists": sum(not track.artists for track in tracks),
            "album": sum(not track.album for track in tracks),
            "duration": sum(not track.duration_ms for track in tracks),
            "isrc": sum(not track.isrc for track in tracks),
        },
        "failures": sum(
            count
            for row in providers.values()
            for outcome, count in row["outcomes"].items()
            if outcome in FAILURES
        ),
        "providers": providers,
        "language_workflow": get_setting(session, "language_report:" + job_id, {}),
        "title_fallback": execution.get("title_fallback_report"),
    }
