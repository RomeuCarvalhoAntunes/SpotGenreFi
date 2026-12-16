from datetime import datetime, timedelta, timezone
from email.utils import format_datetime

from app.jobs import RequestGate
from app.retry import retry_after_seconds, retry_delay


def test_retry_after_accepts_http_date_and_never_shortens_backoff():
    now = datetime(2026, 12, 16, tzinfo=timezone.utc)
    date = format_datetime(now + timedelta(seconds=45), usegmt=True)
    assert retry_after_seconds(date, now) == 45
    assert retry_delay("musicbrainz", 0, date, now) == 45
    assert retry_delay("musicbrainz", 0, "0") == 10
    assert retry_delay("musicbrainz", 1, "0") == 20
    assert retry_delay("discogs", 0, "75") == 75
    for value in (None, "invalid", "nan", "inf"):
        assert retry_after_seconds(value, now) is None
    assert retry_after_seconds("-10", now) == 0


def test_gate_slows_down_after_failures_and_recovers_gradually():
    gate = RequestGate(1.1)
    gate.penalize()
    assert gate.interval == 2.2
    for _ in range(20):
        gate.penalize()
    assert gate.interval == 10
    gate.recovered()
    assert gate.interval == 10
    for _ in range(100):
        gate.recovered()
    assert gate.interval == 1.1
