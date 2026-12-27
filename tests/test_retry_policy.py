from datetime import datetime, timedelta, timezone
from email.utils import format_datetime

from app.jobs import RequestGate
from app.retry import retry_after_seconds, retry_delay, register_failure
from app.config import Settings
from app.enrichment import Enricher, decode_reply
from app.evidence import SourceError
import time
import pytest
import httpx
import threading
from concurrent.futures import ThreadPoolExecutor


def test_musicbrainz_parallel_calls_share_one_request_per_second(tmp_path):
    enricher = Enricher(Settings(tmp_path))
    starts, lock = [], threading.Lock()

    def respond(request):
        with lock:
            starts.append(time.monotonic())
        return httpx.Response(200, json={"recordings": []})

    enricher.http.close()
    enricher.http = httpx.Client(transport=httpx.MockTransport(respond))
    try:
        assert enricher.gates["musicbrainz.org"].base_interval == 1.0

        def request(index):
            return enricher.request(
                "https://musicbrainz.org/ws/2/recording", {"query": str(index)}
            )

        with ThreadPoolExecutor(max_workers=3) as pool:
            assert len(list(pool.map(request, range(3)))) == 3
        assert len(starts) == 3
        assert all(b - a >= 0.99 for a, b in zip(starts, starts[1:]))
    finally:
        enricher.http.close()


def test_failure_budget_is_per_track_and_shared_across_lookup_steps():
    first_track, next_track = {}, {}
    assert register_failure(first_track)
    assert register_failure(first_track)
    # Outra etapa da mesma música consome o mesmo orçamento, não mais três.
    assert not register_failure(first_track)
    assert first_track["failures"] == 3
    assert register_failure(next_track)
    assert next_track["failures"] == 1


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


def test_final_failure_keeps_server_cooldown_for_the_next_track(tmp_path):
    enricher = Enricher(Settings(tmp_path))
    metadata, waits = {}, []
    enricher.context.wait = lambda delay, reason: waits.append(delay)
    try:
        error = SourceError("unavailable", "Serviço indisponível.", 503, retry_after=90)
        remaining = [
            enricher.recover("musicbrainz", error, metadata)[0] for _ in range(3)
        ]
        assert remaining == [True, True, False]
        assert waits == [90, 90, 90]
        assert enricher.gates["musicbrainz.org"].next_request - time.monotonic() > 89
        assert metadata["failures"] == 3
        assert not enricher.provider_events["musicbrainz"].is_set()
        assert not enricher.cancel_event.is_set()
    finally:
        enricher.http.close()


def test_recovery_delay_uses_total_track_failures_across_lookup_steps(tmp_path):
    enricher = Enricher(Settings(tmp_path))
    try:
        metadata = {}
        error = SourceError("unavailable", "Serviço indisponível.", 503)
        assert [
            enricher.recover("musicbrainz", error, metadata)[1] for _ in range(3)
        ] == [10, 20, 40]
        assert enricher.recover("musicbrainz", error, {}) == (True, 10)
    finally:
        enricher.http.close()


def test_musicbrainz_explicit_throttle_is_distinct_from_temporary_outage():
    for body, expected in (
        (
            {"error": "Your requests are exceeding the allowable rate limit."},
            "rate_limit",
        ),
        (
            {"error": "The MusicBrainz web service is busy. Please try again later."},
            "unavailable",
        ),
    ):
        with pytest.raises(SourceError) as error:
            decode_reply("musicbrainz", 503, body)
        assert error.value.outcome == expected


def test_rejected_parameters_do_not_retry_or_pause_the_provider(tmp_path):
    enricher = Enricher(Settings(tmp_path))
    try:
        metadata = {}
        result = enricher.recover(
            "musicbrainz",
            SourceError("invalid_response", "Consulta rejeitada.", 400),
            metadata,
        )
        assert result == (False, 0)
        assert metadata["failures"] == 1
        assert enricher.gates["musicbrainz.org"].next_request == 0
        assert not enricher.provider_events["musicbrainz"].is_set()
    finally:
        enricher.http.close()


def test_unexpected_listenbrainz_format_explains_html_without_accepting_missing_tags():
    with pytest.raises(SourceError) as error:
        decode_reply("listenbrainz", 200, None, content_type="text/html")
    assert error.value.outcome == "invalid_response"
    assert "HTML" in str(error.value) and "objeto JSON" in str(error.value)
    with pytest.raises(SourceError) as error:
        decode_reply("listenbrainz", 200, [], content_type="application/json")
    assert error.value.outcome == "invalid_response"
    assert "lista JSON" in str(error.value)
    with pytest.raises(SourceError) as error:
        decode_reply("listenbrainz", 400, {"error": "Invalid request"})
    assert "HTTP 400" in str(error.value)
    assert "era esperado" not in str(error.value)
