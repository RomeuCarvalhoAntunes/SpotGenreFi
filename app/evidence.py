"""Validade das evidências e histórico de consultas, sem dados de autenticação."""

from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select

from app.models import Evidence, SourceAttempt, utcnow
from app.spotify import RemoteError
from app.track_data import recording_key
from app.providers import PROVIDERS

OUTCOMES = {
    "matched": "Evidência encontrada",
    "no_match": "Sem correspondência",
    "configuration": "Configuração incompleta",
    "authorization": "Autorização rejeitada",
    "access_blocked": "Site bloqueou a consulta",
    "request_blocked": "Página bloqueada pelo site",
    "rate_limit": "Limite atingido",
    "unavailable": "Fonte indisponível",
    "invalid_response": "Resposta incompatível",
    "stopped": "Consulta parada",
    "unknown": "Falha anterior sem código registrado",
}
FAILURES = set(OUTCOMES) - {"matched", "no_match", "stopped"}


class SourceError(RemoteError):
    def __init__(
        self, outcome, message, http_status=None, service_code=None, retry_after=None
    ):
        super().__init__(message)
        self.outcome, self.http_status = outcome, http_status
        self.service_code = str(service_code) if str(service_code).isdigit() else None
        self.retry_after = retry_after


def fresh(item, now=None, track=None):
    if item.error:
        return False
    if item.payload.get("dependency_missing"):
        return False
    if item.provider not in PROVIDERS:
        return True
    if (
        track is not None
        and item.payload.get("_identity")
        and item.payload["_identity"] != recording_key(track)
    ):
        return False
    if (
        (item.provider == "discogs" or item.payload.get("scope") == "release")
        and track is not None
        and item.payload.get("_album", getattr(track, "album", ""))
        != getattr(track, "album", "")
    ):
        return False
    if item.payload.get("matched") and item.provider != "discogs":
        return True
    try:
        stamp = datetime.fromisoformat(
            (
                item.payload.get("source_fetched_at")
                if item.provider == "discogs"
                else None
            )
            or item.fetched_at
        )
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        lifetime = (
            timedelta(hours=6) if item.provider == "discogs" else timedelta(days=30)
        )
        return stamp >= (now or datetime.now(timezone.utc)) - lifetime
    except (ValueError, TypeError):
        return False


def latest_attempts(session, track_uri=None):
    query = select(func.max(SourceAttempt.id)).group_by(
        SourceAttempt.track_uri, SourceAttempt.provider
    )
    if track_uri is not None:
        query = query.where(SourceAttempt.track_uri == track_uri)
    return list(
        session.scalars(select(SourceAttempt).where(SourceAttempt.id.in_(query)))
    )


def save_result(
    session,
    track_uri,
    provider,
    outcome,
    payload,
    url,
    *,
    job_id=None,
    started_at=None,
    elapsed=0,
    metadata=None,
    error=None,
    diagnostic=False,
):
    metadata = metadata or {}
    category = error.outcome if isinstance(error, SourceError) else outcome
    message = (
        str(error)
        if isinstance(error, SourceError)
        else OUTCOMES.get(category, "Consulta concluída.")
    )
    if provider == "lastfm" and metadata.get("method") == "public_page":
        message = "Last.fm por scraping · " + message
    if category in FAILURES and metadata.get("failures"):
        message += f" Falhas nesta música/fonte: {metadata['failures']}/3."
    attempt = SourceAttempt(
        track_uri=track_uri,
        job_id=job_id,
        provider=provider,
        outcome=category,
        started_at=started_at or utcnow(),
        finished_at=utcnow(),
        duration_ms=round(elapsed * 1000),
        request_count=metadata.get("requests", 0),
        http_status=error.http_status
        if isinstance(error, SourceError) and error.http_status is not None
        else metadata.get("http_status"),
        service_code=error.service_code
        if isinstance(error, SourceError)
        else metadata.get("service_code"),
        message=message,
    )
    session.add(attempt)
    if diagnostic or category == "stopped":
        return attempt
    item = session.scalar(
        select(Evidence).where(
            Evidence.track_uri == track_uri, Evidence.provider == provider
        )
    )
    if item is None:
        item = Evidence(track_uri=track_uri, provider=provider, payload={}, error="")
        session.add(item)
    # Uma consulta sem resultado novo nunca apaga a última correspondência válida.
    if category == "matched" or not (item.payload or {}).get("matched"):
        if category in {"matched", "no_match"}:
            item.payload, item.url, item.error = payload, url, ""
            item.fetched_at = attempt.finished_at
        elif not (item.payload or {}).get("matched"):
            item.error = message
            item.fetched_at = attempt.finished_at
    return attempt
