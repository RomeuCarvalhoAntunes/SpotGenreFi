"""Dados de domínio e SQLite reais; sem simular navegador ou respostas de serviços."""

from datetime import datetime, timezone
from types import SimpleNamespace
import threading

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select

from app.calibration import tags_for
from app.classifier import classify
from app.config import Settings
from app.enrichment import Enricher
from app.evidence import save_result
from app.jobs import RequestGate, SourceStopped
from app.lastfm_web import LastfmWeb, context_payload, page_payload, track_path
from app.main import create_app
from app.models import Genre, SourceAttempt, Track, Job


def domain_track():
    return SimpleNamespace(
        uri="local:domain",
        title="Domain",
        artists=[{"name": "Credit"}],
        album="Album",
        duration_ms=180000,
        isrc="",
        manual_language="en",
    )


def test_scraping_track_tags_require_same_track_section_title_credit_and_duration():
    track = domain_track()
    data = {
        "title": "Domain",
        "artist": "Credit",
        "url": "/music/Credit/_/Domain",
        "duration": "3:00",
        "sections": [
            {"url": "/music/Credit/+tags", "tags": ["jazz"]},
            {"url": "/music/Credit/_/Domain/+tags", "tags": ["pop"]},
        ],
    }
    payload = page_payload(track, data)
    assert payload["matched"] and payload["tags"] == ["pop"]
    assert payload["scope"] == "recording" and payload["method"] == "public_page"
    for update in (
        {"title": "Domain - Live"},
        {"artist": "Other"},
        {"duration": "3:15"},
        {"url": "/music/Other/_/Domain"},
        {"sections": data["sections"][:1]},
    ):
        assert not page_payload(track, {**data, **update})["matched"]
    assert track_path("https://example.org/music/Credit/_/Domain") is None
    assert track_path("/music/Credit/_/Domain/+tags") is None


def test_scraping_fallback_identifies_release_and_artist_as_context_only(tmp_path):
    track = domain_track()
    release = context_payload(
        track,
        {
            "url": "/music/Credit/Album",
            "title": "Album",
            "artist": "Credit",
            "sections": [{"url": "/music/Credit/Album/+tags", "tags": ["pop"]}],
        },
        "release",
    )
    artist = context_payload(
        track,
        {
            "url": "/music/Credit",
            "title": "Credit",
            "sections": [{"url": "/music/Credit/+tags", "tags": ["pop"]}],
        },
        "artist",
    )
    assert release["matched"] and release["album_tags"] == ["pop"]
    assert artist["matched"] and artist["artist_tags"] == ["pop"]
    assert not release["recording_match"] and not artist["recording_match"]
    assert "tags" not in artist and "tags" not in release
    app = create_app(Settings(tmp_path))
    with app.state.db.session() as session:
        genres = {g.id: g for g in session.scalars(select(Genre))}
    for payload in (artist, release):
        evidence = SimpleNamespace(
            provider="lastfm",
            payload=payload,
            error="",
            fetched_at=datetime.now(timezone.utc).isoformat(),
        )
        decision = classify(track, [evidence], genres)
        assert decision.status == "suggested" and "pop-int" in decision.candidates
        assert tags_for([evidence], track) == set()
    app.state.db.engine.dispose()


def test_scraping_stop_prevents_browser_start_and_cleanup_is_on_own_thread():
    canceled, source = threading.Event(), threading.Event()
    source.set()
    browser = LastfmWeb("chrome", canceled, source, RequestGate(5))
    try:
        with pytest.raises(SourceStopped):
            browser.read(domain_track(), {}, lambda *args: None)
        assert browser.browser is None
    finally:
        browser.close()
    assert browser.playwright is browser.context is None


def test_scraping_is_explicit_in_settings_analysis_evidence_and_history(tmp_path):
    app = create_app(Settings(tmp_path, lastfm_mode="web"))
    with app.state.db.session() as session:
        session.add(Track(uri="local:domain", title="Domain"))
        session.flush()
        save_result(
            session,
            "local:domain",
            "lastfm",
            "matched",
            {
                "matched": True,
                "method": "public_page",
                "scope": "artist",
                "artist_tags": ["pop"],
            },
            "https://www.last.fm/music/Credit",
            metadata={"method": "public_page", "requests": 2, "http_status": 200},
        )
    with TestClient(app) as client:
        for path in ("/settings", "/analysis", "/track/local%3Adomain"):
            text = client.get(path).text
            assert "Last.fm · scraping" in text
        assert "apenas contexto" in client.get("/track/local%3Adomain").text
    with app.state.db.session() as session:
        assert "por scraping" in session.scalar(select(SourceAttempt)).message
    app.state.db.engine.dispose()


def test_missing_track_metadata_does_not_open_browser_or_call_api(tmp_path):
    enricher = Enricher(Settings(tmp_path, lastfm_mode="web"))
    try:
        payload, _ = enricher.lastfm(SimpleNamespace(title="", artists=[]))
        assert not payload["matched"]
        assert enricher.lastfm_browser is None
    finally:
        enricher.http.close()


def test_loading_updated_pages_keeps_stopped_session_idle(tmp_path):
    app = create_app(Settings(tmp_path, lastfm_mode="web"))
    with app.state.db.session() as session:
        session.add(
            Job(
                id="domain-stopped",
                kind="classify",
                state="stopped",
                processed=12,
                total=24,
            )
        )
    with TestClient(app) as client:
        for path in ("/analysis", "/settings", "/"):
            assert client.get(path).status_code == 200
        assert client.get("/api/progress").json()["busy"] is False
    with app.state.db.session() as session:
        assert len(list(session.scalars(select(Job)))) == 1
        assert session.get(Job, "domain-stopped").state == "stopped"
        assert session.scalar(select(SourceAttempt)) is None
    app.state.db.engine.dispose()


def test_page_cache_revalidates_recording_identity_without_creating_tags():
    import time

    track = domain_track()
    url = "https://www.last.fm/music/Credit/_/Domain"
    data = {
        "title": track.title,
        "artist": "Credit",
        "url": "/music/Credit/_/Domain",
        "duration": "3:00",
        "sections": [{"url": "/music/Credit/_/Domain/+tags", "tags": ["domain-tag"]}],
    }
    browser = LastfmWeb("chrome", threading.Event(), threading.Event(), RequestGate(5))
    browser.page_cache[("recording", url)] = (time.monotonic(), data)
    try:
        metadata = {}
        payload, _ = browser.pool.submit(
            browser._page, track, url, "recording", metadata, lambda *args: None
        ).result()
        assert payload["matched"] and payload["tags"] == ["domain-tag"]
        assert metadata.get("requests", 0) == 0 and browser.browser is None
        track.duration_ms = 210000
        payload, _ = browser.pool.submit(
            browser._page, track, url, "recording", metadata, lambda *args: None
        ).result()
        assert not payload["matched"] and payload["tags"] == []
        assert browser.browser is None
    finally:
        browser.close()


def test_refused_page_is_not_requested_again_or_replaced_with_invented_tags():
    from app.evidence import SourceError

    track = domain_track()
    url = "https://www.last.fm/music/Credit/_/Domain"
    browser = LastfmWeb("chrome", threading.Event(), threading.Event(), RequestGate(5))
    browser.blocked_pages.add(url)
    metadata = {}
    try:
        with pytest.raises(SourceError) as error:
            browser.pool.submit(
                browser._page, track, url, "recording", metadata, lambda *args: None
            ).result()
        assert error.value.outcome == "request_blocked"
        assert error.value.http_status is None
        assert metadata.get("requests", 0) == 0
        assert metadata["blocked_cache_hit"]
        assert browser.browser is None
    finally:
        browser.close()


def cache_context(browser, scope, tags):
    import time

    path = "/music/Credit/Album" if scope == "release" else "/music/Credit"
    browser.page_cache[(scope, "https://www.last.fm" + path)] = (
        time.monotonic(),
        {
            "url": path,
            "title": "Album" if scope == "release" else "Credit",
            "artist": "Credit",
            "sections": [{"url": path + "/+tags", "tags": tags}],
        },
    )


@pytest.mark.parametrize("scope", ["release", "artist"])
def test_refused_recording_still_uses_verified_context_cache(scope):
    from app.providers import recording_tags

    browser = LastfmWeb("chrome", threading.Event(), threading.Event(), RequestGate(5))
    browser.blocked_pages.add("https://www.last.fm/music/Credit/_/Domain")
    if scope == "artist":
        browser.blocked_pages.add("https://www.last.fm/music/Credit/Album")
    cache_context(browser, scope, ["domain-tag"])
    try:
        metadata = {}
        payload, _ = browser.read(domain_track(), metadata, lambda *args: None)
        assert payload["matched"] and payload["scope"] == scope
        assert not payload["recording_match"] and recording_tags(payload) == []
        assert payload["album_tags" if scope == "release" else "artist_tags"] == [
            "domain-tag"
        ]
        assert metadata.get("requests", 0) == metadata.get("failures", 0) == 0
        assert metadata["page_cache_hits"] == 1
        assert not metadata.get("blocked_cache_hit")
        assert browser.browser is None
    finally:
        browser.close()


def test_all_refused_contexts_remain_failure_without_opening_browser():
    from app.evidence import SourceError

    browser = LastfmWeb("chrome", threading.Event(), threading.Event(), RequestGate(5))
    browser.blocked_pages.update(
        "https://www.last.fm" + path
        for path in ("/music/Credit/_/Domain", "/music/Credit/Album", "/music/Credit")
    )
    try:
        metadata = {}
        with pytest.raises(SourceError) as error:
            browser.read(domain_track(), metadata, lambda *args: None)
        assert error.value.outcome == "request_blocked"
        assert metadata.get("requests", 0) == 0 and browser.browser is None
    finally:
        browser.close()


def test_matching_pages_without_tags_are_not_saved_as_positive_coverage():
    import time

    browser = LastfmWeb("chrome", threading.Event(), threading.Event(), RequestGate(5))
    url = "https://www.last.fm/music/Credit/_/Domain"
    browser.page_cache[("recording", url)] = (
        time.monotonic(),
        {
            "url": url,
            "title": "Domain",
            "artist": "Credit",
            "duration": "3:00",
            "sections": [{"url": url + "/+tags", "tags": []}],
        },
    )
    cache_context(browser, "release", [])
    cache_context(browser, "artist", [])
    try:
        metadata = {}
        payload, _ = browser.read(domain_track(), metadata, lambda *args: None)
        assert not payload["matched"] and payload["tags"] == []
        assert metadata["page_cache_hits"] == 3
        assert metadata.get("requests", 0) == 0 and browser.browser is None
    finally:
        browser.close()
