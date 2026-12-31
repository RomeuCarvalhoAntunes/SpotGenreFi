"""Disponibilidade observada: somente tentativas reais, sem sondagens externas."""

from datetime import datetime, timedelta, timezone
import re

from sqlalchemy import or_, select

from app.evidence import FAILURES
from app.models import SourceAttempt
from app.source_catalog import SOURCES

WINDOW_MINUTES = 60
SAMPLE_LIMIT = 20


def observed_health(session, execution):
    cutoff = (
        datetime.now(timezone.utc) - timedelta(minutes=WINDOW_MINUTES)
    ).isoformat()
    result = []
    for key, name, _, _ in SOURCES:
        providers = [key, "wikidata_direct"] if key == "wikidata" else [key]
        observations = []
        rows = session.execute(
            select(
                SourceAttempt.outcome,
                SourceAttempt.http_status,
                SourceAttempt.request_count,
                SourceAttempt.finished_at,
            )
            .where(
                SourceAttempt.provider.in_(providers),
                SourceAttempt.finished_at >= cutoff,
                SourceAttempt.outcome != "stopped",
                or_(
                    SourceAttempt.request_count > 0,
                    SourceAttempt.outcome.in_(["configuration", "authorization"]),
                ),
            )
            .order_by(SourceAttempt.id.desc())
            .limit(SAMPLE_LIMIT)
        ).all()
        for outcome, http, requests, at in rows:
            if outcome == "stopped":
                continue
            if outcome in {"configuration", "authorization"}:
                observations.append((at, False))
            elif requests > 0:
                if outcome in {"matched", "no_match"} and (
                    http is None
                    or 200 <= http < 300
                    or (outcome == "no_match" and http == 404)
                ):
                    observations.append((at, True))
                elif outcome in FAILURES or (http and http >= 400):
                    observations.append((at, False))
        if key == "spotify":
            for event in execution.get("events", []):
                if event.get("provider") != key or event.get("at", "") < cutoff:
                    continue
                code = re.search(r"HTTP\s*(\d{3})", event.get("message", ""), re.I)
                if event.get("state") in {"error", "source_error"}:
                    observations.append((event["at"], False))
                elif event.get("state") == "response" and code:
                    observations.append((event["at"], 200 <= int(code[1]) < 400))
        observations = sorted(observations, reverse=True)[:SAMPLE_LIMIT]
        success = any(value for _, value in observations)
        failure = any(not value for _, value in observations)
        state = (
            "intermittent"
            if success and failure
            else "working" if success else "error" if failure else "unknown"
        )
        result.append(
            {
                "id": key,
                "name": name,
                "state": state,
                "last_at": observations[0][0] if observations else None,
                "samples": len(observations),
            }
        )
    return result
