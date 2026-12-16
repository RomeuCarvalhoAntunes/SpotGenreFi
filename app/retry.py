"""Intervalos de recuperação: Retry-After pode ser segundos ou uma data HTTP."""

from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from math import isfinite

MAX_TRACK_FAILURES = 3


def register_failure(metadata):
    """O mesmo limite acompanha todos os passos da música nessa fonte."""
    metadata["failures"] = min(MAX_TRACK_FAILURES, metadata.get("failures", 0) + 1)
    return metadata["failures"] < MAX_TRACK_FAILURES


def retry_after_seconds(value, now=None):
    if value is None:
        return None
    try:
        seconds = float(value)
        return max(0, seconds) if isfinite(seconds) else None
    except (ValueError, TypeError, OverflowError):
        try:
            stamp = parsedate_to_datetime(str(value))
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=timezone.utc)
            return max(0, (stamp - (now or datetime.now(timezone.utc))).total_seconds())
        except (ValueError, TypeError, OverflowError):
            return None


def retry_delay(provider, attempt, value=None, now=None):
    base = 10 if provider == "musicbrainz" else 5
    return max(base * (2**attempt), retry_after_seconds(value, now) or 0)
