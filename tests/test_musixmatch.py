"""Validação de contratos e SQLite real, sem clientes HTTP simulados."""

from types import SimpleNamespace
import pytest
from sqlalchemy import select
from fastapi.testclient import TestClient
import re
from app.musixmatch import validate_recording, language_payload, decode_musixmatch
from app.evidence import SourceError
from app.enrichment import Enricher
from app.config import Settings
from app.providers import resolve_providers
from app.main import create_app
from app.models import Track, Evidence, SourceAttempt
from app.routes_languages import language_queue


def inputs():
    track = SimpleNamespace(
        title="Domain",
        artists=[{"name": "Credit"}],
        duration_ms=180000,
        isrc="BRABC2000001",
    )
    recording = {
        "track_id": 123,
        "track_isrc": track.isrc,
        "track_name": track.title,
        "artist_name": "Credit",
        "track_length": 180,
    }
    return track, recording


@pytest.mark.parametrize(
    "field,value",
    [
        ("track_isrc", "USABC2000001"),
        ("track_name", "Domain - Live"),
        ("artist_name", "Other"),
        ("track_length", 185),
        ("track_length", None),
        ("track_length", float("inf")),
        ("track_id", True),
    ],
)
def test_recording_identity_must_match(field, value):
    track, recording = inputs()
    assert validate_recording(track, recording)
    assert not validate_recording(track, {**recording, field: value})


def test_only_verified_declared_language_is_applied_and_lyrics_are_not_copied():
    _, recording = inputs()
    raw = {
        "lyrics_id": 456,
        "lyrics_language": "en",
        "verified": 1,
        "lyrics_body": "private-domain-text",
    }
    payload = language_payload(recording, raw)
    assert payload["language"] == "en" and payload["provider_verified"]
    assert "lyrics_body" not in payload and "private-domain-text" not in str(payload)
    candidate = language_payload(recording, {**raw, "verified": 0})
    assert "language" not in candidate and candidate["language_candidate"] == "en"
    assert "language" not in language_payload(recording, {**raw, "restricted": 1})
    conflict = language_payload(recording, {**raw, "instrumental": 1})
    assert conflict["conflict"] and "language" not in conflict
    instrumental = language_payload(recording, {"verified": 1, "instrumental": 1})
    assert instrumental["language"] == "zxx"


@pytest.mark.parametrize(
    "code,outcome",
    [
        (401, "authorization"),
        (402, "configuration"),
        (429, "rate_limit"),
        (503, "unavailable"),
    ],
)
def test_api_status_inside_http_success_is_not_treated_as_data(code, outcome):
    with pytest.raises(SourceError) as e:
        decode_musixmatch({"message": {"header": {"status_code": code}, "body": {}}})
    assert e.value.outcome == outcome
    assert decode_musixmatch({"message": {"header": {"status_code": 404}}}) is None


def test_optional_source_is_not_queried_by_default_and_missing_key_makes_no_requests(
    tmp_path,
):
    assert "musixmatch" not in resolve_providers()
    enricher = Enricher(Settings(tmp_path))
    try:
        with pytest.raises(SourceError) as e:
            enricher.musixmatch(inputs()[0])
        assert e.value.outcome == "configuration"
        assert not getattr(enricher.context, "metadata", {}).get("requests")
    finally:
        enricher.http.close()
    app = create_app(Settings(tmp_path))
    with TestClient(app) as client:
        page = client.get("/languages")
        csrf = re.search(r'name="csrf-token" content="([^"]+)"', page.text)[1]
        assert client.post("/languages/query-declared").status_code == 403
        response = client.post(
            "/languages/query-declared", data={"csrf": csrf, "limit": "50"}
        )
        assert response.status_code == 400 and "MUSIXMATCH_API_KEY" in response.text
    with app.state.db.session() as session:
        assert session.scalar(select(SourceAttempt)) is None


def test_language_only_collection_keeps_genre_state_and_excludes_completed_queries(
    tmp_path,
):
    app = create_app(Settings(tmp_path))
    service = app.state.service
    track, _ = inputs()
    with service.db.session() as session:
        for key in ("one", "two"):
            session.add(
                Track(
                    uri="domain:" + key,
                    title=track.title,
                    artists=track.artists,
                    duration_ms=track.duration_ms,
                    isrc=track.isrc,
                    status="suggested",
                    language="und",
                    genre_id="rock-int",
                    suggestions=["rock-int"],
                    reason="Previous genre review",
                )
            )
    service.execution = {"language_task": "declared_language"}
    with service.db.session() as session:
        assert len(language_queue(session)["declared_language"]) == 2
    service.record_source_result(
        "domain:one",
        "musixmatch",
        "matched",
        {"matched": True, "language": "es", "provider_verified": True},
        "https://www.musixmatch.com",
    )
    with service.db.session() as session:
        assert session.get(Track, "domain:one").language == "und"
    service.resolve_language_one("domain:one")
    with service.db.session() as session:
        one = session.get(Track, "domain:one")
        two = session.get(Track, "domain:two")
        assert (one.language, two.language) == ("es", "und")
        assert one.genre_id == "rock-int" and one.status == "suggested"
        assert one.suggestions == ["rock-int"] and one.reason == "Previous genre review"
        session.add(
            Evidence(
                track_uri=two.uri, provider="musixmatch", payload={"matched": False}
            )
        )
    with service.db.session() as session:
        assert language_queue(session)["declared_language"] == []
