"""Genius scraping: identidade, privacidade, cache e concorrência entre fontes."""

import json
import threading
import time
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import select

from app.analysis import Analyzer
from app.config import Settings
from app.enrichment import Enricher
from app.evidence import SourceError
from app.genius_language import VERSION as API_VERSION
from app.genius_web import (
    VERSION,
    GeniusReader,
    allowed_page,
    collect,
    completed,
    embedded_json,
    parse_page,
)
from app.jobs import RequestGate, SourceStopped
from app.main import create_app
from app.models import Evidence, Job, Track
from app.track_data import recording_key

URL = "https://genius.com/Singer-example-lyrics"


def track():
    return Track(
        uri="domain:genius-web",
        title="Example",
        artists=[{"name": "Singer"}],
        duration_ms=0,
        isrc="",
        album="",
        language="und",
        manual_language="",
    )


def page(lyrics="A short sample", **song_fields):
    song = {
        "id": 123,
        "title": "Example",
        "primaryArtist": {"name": "Singer"},
        "tags": [9],
        **song_fields,
    }
    data = {
        "entities": {
            "songs": {"123": song},
            "tags": {
                "9": {"id": 9, "name": "Electronic", "type": "tag"},
                "8": {"id": 8, "name": "Wrong artist tag", "type": "tag"},
            },
        }
    }
    # Genius embeds JSON inside a JavaScript string; nothing here is executable.
    literal = json.dumps(json.dumps(data))
    return (
        f'<html lang="fr"><h1>Example</h1><script>window.__PRELOADED_STATE__ = JSON.parse({literal});</script>'
        f'<div data-lyrics-container="true">{lyrics}</div></html>'
    )


def metadata():
    return {
        "matched": True,
        "genius_song_id": 123,
        "source_title": "Example",
        "source_artist": "Singer",
    }


def saved(t, *, matched=True):
    return SimpleNamespace(
        provider="genius_language",
        error="",
        url=URL,
        payload={
            **metadata(),
            "matched": matched,
            "genius_version": API_VERSION,
            "_identity": recording_key(t),
        },
    )


def test_page_identity_tags_and_text_never_leave_parser():
    text = 'A short <div data-lyrics-container="true">sample</div><br>with a line'
    payload = parse_page(track(), page(text), URL, metadata())
    assert payload["tags"] == ["Electronic"]
    assert payload["analyzed_words"] == 6
    assert payload["language"] == "und"  # html lang must not define the song language.
    assert payload["page_identity_verified"] and payload["lyrics_found"]
    assert payload["scope"] == "song"
    assert len(payload["source_text_hash"]) == 64
    assert "A short" not in repr(payload) and "data-lyrics" not in repr(payload)


@pytest.mark.parametrize(
    "fields", [{"id": 999}, {"title": "Other"}, {"primaryArtist": {"name": "Other"}}]
)
def test_page_rejects_other_song_or_artist(fields):
    with pytest.raises(SourceError, match="não confirmou"):
        parse_page(track(), page(**fields), URL, metadata())


def test_empty_or_repeated_names_do_not_imply_instrumental():
    for text in ["", "Example " * 80]:
        payload = parse_page(track(), page(text), URL, metadata())
        assert payload["language"] == "und"
        assert not payload.get("instrumental")
    assert (
        parse_page(track(), page("[Instrumental]"), URL, metadata())["language"]
        == "zxx"
    )


def test_explicit_language_conflict_and_wrong_entity_tags(monkeypatch):
    monkeypatch.setattr(
        "app.genius_web.analyze_lyrics", lambda text: {"language": "en"}
    )
    result = parse_page(
        track(),
        page("Synthetic test text", language="es", tags=[8, {"name": "Pop"}]),
        URL,
        metadata(),
    )
    assert result["language"] == "en" and result["metadata_conflict"]
    # Only the actual song's references may resolve tags.
    assert result["tags"] == ["Pop", "Wrong artist tag"]
    result = parse_page(track(), page("Synthetic text", tags=[123]), URL, metadata())
    assert result["tags"] == []


def test_json_string_is_decoded_without_javascript_execution(tmp_path):
    value = {"name": "Singer's / music", "other": 'a "quote"'}
    quoted = (
        json.dumps(value).replace("\\", "\\\\").replace("'", "\\'").replace("/", "\\/")
    )
    assert list(
        embedded_json("window.__PRELOADED_STATE__=JSON.parse('" + quoted + "');")
    ) == [value]
    assert (
        list(
            embedded_json(
                "window.__PRELOADED_STATE__=JSON.parse(require('fs').readFileSync('x'));"
            )
        )
        == []
    )
    assert list(embedded_json("JSON.parse('{}')")) == []


@pytest.mark.parametrize(
    "url",
    [
        "http://genius.com/Singer-example-lyrics",
        "https://evil.test/Singer-example-lyrics",
        URL + "?token=secret",
        "https://user@genius.com/Singer-example-lyrics",
        "https://genius.com/api/songs/123",
        URL + "#lyrics",
    ],
)
def test_scraper_accepts_only_public_song_page_urls(url):
    assert not allowed_page(url)


def test_cached_api_negative_skips_scraping_and_cached_hit_avoids_api(tmp_path):
    t = track()
    enricher = Enricher(Settings(tmp_path))
    reader = SimpleNamespace(
        trace={"requests": 1}, read=lambda *args: ({"matched": True}, URL)
    )
    enricher.genius_reader = reader
    try:
        result, _ = collect(enricher, t, {"genius_language": saved(t, matched=False)})
        assert result["matched"] is False
        result, _ = collect(enricher, t, {"genius_language": saved(t)})
        assert result["matched"] is True
        item = SimpleNamespace(
            provider="genius_web",
            error="",
            payload={"_identity": recording_key(t), "genius_web_version": VERSION},
        )
        assert completed(t, item)
        item.payload["genius_web_version"] = "older"
        assert not completed(t, item)
    finally:
        enricher.http.close()


def test_reader_respects_robots_no_auth_media_or_external_redirect(monkeypatch):
    import app.genius_web as module

    seen = []

    def handler(request):
        seen.append(request.url.path)
        assert "authorization" not in request.headers
        if request.url.path == "/robots.txt":
            return httpx.Response(
                200, text="User-agent: *\nDisallow: /Singer-example-lyrics"
            )
        pytest.fail("robots disallow must prevent page fetch")

    original = httpx.Client
    monkeypatch.setattr(
        module.httpx,
        "Client",
        lambda **kw: original(transport=httpx.MockTransport(handler), **kw),
    )
    monkeypatch.setattr(
        "app.language_llm_sources.pinned_request", lambda url: (url, {}, {})
    )
    reader = GeniusReader(threading.Event(), RequestGate(0))
    with pytest.raises(SourceError) as exc:
        reader.read(track(), URL, metadata(), threading.Event())
    assert exc.value.outcome == "request_blocked"
    assert seen == ["/robots.txt"]

    def redirected(request):
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nAllow: /")
        return httpx.Response(302, headers={"location": "https://evil.test/file"})

    monkeypatch.setattr(
        module.httpx,
        "Client",
        lambda **kw: original(transport=httpx.MockTransport(redirected), **kw),
    )
    reader = GeniusReader(threading.Event(), RequestGate(0))
    with pytest.raises(SourceError, match="Redirecionamento"):
        reader.read(track(), URL, metadata(), threading.Event())


def test_three_failures_leave_other_source_running(tmp_path, monkeypatch):
    enricher = Enricher(Settings(tmp_path))
    calls = []

    def fail(*args):
        calls.append(1)
        raise SourceError("unavailable", "Temporary", http_status=503)

    enricher.genius_reader = SimpleNamespace(trace={"requests": 1}, read=fail)
    monkeypatch.setattr("app.genius_web.retry_delay", lambda *args: 0)
    try:
        with pytest.raises(SourceError):
            collect(enricher, track(), {"genius_language": saved(track())})
        assert len(calls) == 3 and enricher.context.metadata["failures"] == 3
        assert not enricher.provider_events["lastfm"].is_set()
    finally:
        enricher.http.close()


@pytest.mark.parametrize("first", ["lastfm", "genius_web"])
def test_collectors_overlap_and_apply_decision_once_after_both_complete(
    tmp_path, first
):
    service = create_app(Settings(tmp_path)).state.service
    t = track()
    with service.db.session() as session:
        session.add(Job(id="parallel", kind="classify"))
        session.add(t)
    service.execution = {"collect_only": True}
    barrier = threading.Barrier(2)
    completed_sources = []
    applications = []

    def lookup(provider):
        def run(*args):
            barrier.wait(timeout=3)  # A serial pipeline cannot satisfy this.
            if provider != first:
                time.sleep(0.04)
            completed_sources.append(provider)
            return {
                "matched": True,
                "scope": "song",
                "language": "en" if provider == "lastfm" else "es",
                "genius_web_version": VERSION,
                "lyrics_found": True,
                "source_text_hash": "a" * 64,
                "language_analysis_version": "lyrics-3",
                "analyzed_words": 80,
                "languages": {"es": 80},
            }, URL

        return run

    service.enricher.lastfm = lookup("lastfm")
    service.enricher.genius_web = lookup("genius_web")
    original = service.collect_saved_metadata

    def apply(selection=None):
        if selection == {"uris": [t.uri]}:
            applications.append(set(completed_sources))
        return original(selection)

    service.collect_saved_metadata = apply
    Analyzer(
        service,
        "parallel",
        selection={"uris": [t.uri]},
        providers=["lastfm", "genius_web"],
    ).run()
    assert completed_sources[0] == first
    assert applications == [set(), {"lastfm", "genius_web"}]
    with service.db.session() as session:
        assert session.get(Track, t.uri).language == "und"
    # Completed evidence remains reusable without a second network invocation.
    service.enricher.lastfm = lambda *a: pytest.fail("cache")
    service.enricher.genius_web = lambda *a: pytest.fail("cache")
    Analyzer(
        service,
        "parallel",
        selection={"uris": [t.uri]},
        providers=["lastfm", "genius_web"],
    ).run()
    with service.db.session() as session:
        assert len(list(session.scalars(select(Evidence)))) == 2


def test_api_discovery_is_saved_even_when_scraping_fails(tmp_path, monkeypatch):
    service = create_app(Settings(tmp_path)).state.service
    t = track()
    with service.db.session() as session:
        session.add(Job(id="persist", kind="classify"))
        session.add(t)
    service.execution = {"collect_only": True}
    monkeypatch.setattr(
        "app.genius_web.lookup",
        lambda *a: ({**metadata(), "genius_version": API_VERSION}, URL),
    )

    def fail(*args):
        raise SourceError("request_blocked", "Blocked", http_status=403)

    service.enricher.genius_reader = SimpleNamespace(trace={"requests": 1}, read=fail)
    Analyzer(service, "persist", providers=["genius_web"]).run()
    with service.db.session() as session:
        item = session.scalar(
            select(Evidence).where(Evidence.provider == "genius_language")
        )
        assert item and item.payload["genius_song_id"] == 123
        assert not item.error
        assert session.get(Track, t.uri).language == "und"


def test_stopping_genius_does_not_stop_lastfm_or_global_task(tmp_path):
    enricher = Enricher(Settings(tmp_path))
    enricher.provider_events["genius_web"].set()
    try:
        with pytest.raises(SourceStopped):
            collect(enricher, track())
        assert not enricher.cancel_event.is_set()
        assert not enricher.provider_events["lastfm"].is_set()
    finally:
        enricher.http.close()


def test_cancel_interrupts_genius_api_wait_without_stopping_lastfm(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    enricher = Enricher(Settings(tmp_path, genius_access_token="test-only"))
    waiting = threading.Event()
    enricher.gates["api.genius.com"].defer(5)

    def run():
        enricher.context.report = lambda *a: waiting.set()
        return collect(enricher, track())

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(run)
        assert waiting.wait(2)
        enricher.provider_events["genius_web"].set()
        with pytest.raises(SourceStopped):
            future.result(timeout=2)
    assert not enricher.provider_events["lastfm"].is_set()
    assert not enricher.cancel_event.is_set()
    enricher.http.close()


def test_three_failures_skip_song_and_process_next(tmp_path, monkeypatch):
    service = create_app(Settings(tmp_path)).state.service
    first = track()
    second = track()
    second.uri = "domain:second"
    with service.db.session() as session:
        session.add(Job(id="failure-queue", kind="classify"))
        session.add_all([first, second])
        session.flush()
        for t in [first, second]:
            session.add(
                Evidence(
                    track_uri=t.uri,
                    provider="genius_language",
                    payload=saved(t).payload,
                    url=URL,
                )
            )
    calls = []

    def read(t, *args):
        calls.append(t.uri)
        if t.uri == first.uri:
            raise SourceError("unavailable", "Temporary", http_status=503)
        return {
            **metadata(),
            "scope": "song",
            "language": "es",
            "genius_web_version": VERSION,
            "lyrics_found": True,
            "source_text_hash": "b" * 64,
            "language_analysis_version": "lyrics-3",
            "analyzed_words": 80,
            "languages": {"es": 80},
        }, URL

    service.enricher.genius_reader = SimpleNamespace(trace={"requests": 1}, read=read)
    service.execution = {"language_task": "search", "defer_title_fallback": True}
    monkeypatch.setattr("app.genius_web.retry_delay", lambda *a: 0)
    Analyzer(service, "failure-queue", providers=["genius_web"]).run()
    assert calls.count(first.uri) == 3 and calls.count(second.uri) == 1
    with service.db.session() as session:
        assert session.get(Track, first.uri).language == "und"
        assert session.get(Track, second.uri).language == "es"
        assert session.get(Job, "failure-queue").processed == 2
