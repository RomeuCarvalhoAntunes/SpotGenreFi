import json
import socket
import uuid

import httpx
import pytest
from sqlalchemy import select

from app.config import Settings
from app.evidence import SourceError
from app.jobs import OperationStopped
from app.language_llm import LLMLanguageWorkflow, llm_pending
from app.language_llm_client import CodexLanguageClient, LLM_VERSION, prompt_for
from app.language_llm_sources import (
    LanguageSourceVerifier,
    VERIFIER_VERSION,
    allowed_url,
)
from app.lyric_document import verified_document, selected_lyrics
from app.lyric_identity import identity_rule, song_title, PERSONAL_MATCH
from app.main import create_app
from app.models import Evidence, Job, LanguageDecision, Track
from app.public_lyric_urls import pinned_request
from app.track_data import recording_key

TEXT = (
    "We walked along the quiet river after the morning rain. The road was empty and the fields were bright. "
    "I remembered all the stories that my family told me when I was young. Every little house beside the water "
    "seemed to hold a different memory. We stopped beneath an ancient tree and watched the sunlight moving "
    "through the leaves. Nobody spoke for a while because the gentle sound of the water was enough. "
    "Later we followed the narrow path back home, carrying fresh bread and flowers for the evening meal."
)


def track():
    return Track(
        uri="spotify:track:" + "a" * 22,
        title="Example",
        artists=[{"name": "Singer"}],
        album="Album",
        duration_ms=180000,
    )


def setup(tmp_path):
    app = create_app(Settings(data_dir=tmp_path))
    service = app.state.service
    with service.db.session() as session:
        session.add(track())
    return service


def prepare(service):
    identity = uuid.uuid4().hex
    with service.db.session() as session:
        session.add(Job(id=identity, kind="classify"))
    service.running_job = identity
    service.execution = {
        "language_task": "llm",
        "providers": {"codex_language": {"done": 0, "errors": 0}},
    }
    return LLMLanguageWorkflow(service, identity)


def proof(url, language="en"):
    return {
        "url": url,
        "language": language,
        "matching_rule": PERSONAL_MATCH,
        "verification_method": "lyrics_detector",
    }


def test_personal_match_accepts_main_artist_and_song_title_without_secondary_credits():
    t = track()
    t.title = "Example - Radio Version"
    t.artists = [{"name": "Singer"}, {"name": "Guest"}]
    assert not identity_rule(t, "Example", ["Singer"])
    assert identity_rule(t, "Example", ["Singer"], relaxed=True) == PERSONAL_MATCH
    assert not identity_rule(t, "Example", ["Different Singer"], relaxed=True)
    assert not identity_rule(t, "Different Song", ["Singer"], relaxed=True)
    t.title = "Example (Instrumental)"
    assert not identity_rule(t, "Example", ["Singer"], relaxed=True)
    assert song_title("Don't Go (2011 Remaster)") == song_title("Don't Go")


def test_relaxed_metadata_with_another_isrc_is_always_a_personal_match():
    t = track()
    t.isrc = "USAAA2400001"
    html = (
        '<script type="application/ld+json">'
        + json.dumps(
            {
                "@type": "MusicRecording",
                "name": t.title,
                "byArtist": {"name": "Singer"},
                "inLanguage": "en",
                "isrcCode": "USAAA2400002",
            }
        )
        + "</script>"
    )
    url = "https://lyrics.example/song"
    assert verified_document(t, html, url) is None
    result = verified_document(t, html, url, relaxed=True)
    assert result["language"] == "en"
    assert result["matching_rule"] == PERSONAL_MATCH


def test_generic_selection_uses_actual_lyrics_blocks_and_marks_personal_match():
    html = (
        '<html lang="pt"><body><h1>Example Lyrics</h1><h2>Singer</h2><p>Escolha um idioma para a interface.</p><p>'
        + TEXT
        + "</p></body></html>"
    )
    captured = []

    def extract(t, blocks):
        captured.extend(blocks)
        return {
            "original": True,
            "title_block": 0,
            "artist_block": 1,
            "title": "Example",
            "artist": "Singer",
            "lyrics_blocks": [3],
        }

    p = verified_document(
        track(), html, "https://lyrics.example/song", relaxed=True, extractor=extract
    )
    assert p["language"] == "en"
    assert p["matching_rule"] == PERSONAL_MATCH
    assert p["selected_blocks"] == [3]
    assert p["extraction_method"] == "codex_block_selection"
    assert "text" not in p and "lyrics" not in p
    assert len(captured) == 4


@pytest.mark.parametrize(
    "changes",
    [
        {"title_block": 100},
        {"lyrics_blocks": [99]},
        {"lyrics_blocks": [True]},
        {"artist": "Someone Else"},
        {"original": False},
        {"lyrics_blocks": [0]},
    ],
)
def test_invalid_or_fabricated_selection_cannot_assign_language(changes):
    blocks = [
        {"kind": "heading", "text": "Example Lyrics"},
        {"kind": "heading", "text": "Singer"},
        {"kind": "text", "text": TEXT},
    ]
    selection = {
        "original": True,
        "title_block": 0,
        "artist_block": 1,
        "title": "Example",
        "artist": "Singer",
        "lyrics_blocks": [2],
        **changes,
    }
    assert selected_lyrics(track(), blocks, selection, relaxed=True) is None


def test_numeric_substring_is_not_a_song_title_match():
    t = track()
    t.title = "33"
    blocks = [
        {"kind": "heading", "text": "133 Lyrics"},
        {"kind": "heading", "text": "Singer"},
        {"kind": "text", "text": TEXT},
    ]
    selection = {
        "original": True,
        "title_block": 0,
        "artist_block": 1,
        "title": "33",
        "artist": "Singer",
        "lyrics_blocks": [2],
    }
    assert selected_lyrics(t, blocks, selection, relaxed=True) is None


@pytest.mark.parametrize(
    "url",
    [
        "https://127.0.0.1/a",
        "https://[::1]/a",
        "https://169.254.169.254/a",
        "https://localhost/a",
        "https://example.local/a",
        "https://user:secret@example.com/a",
        "https://example.com:8080/a",
        "http://example.com/a",
        "file:///etc/passwd",
        "https://www.google.com/search?q=lyrics",
        "https://www.musixmatch.com/a",
    ],
)
def test_expanded_urls_exclude_private_services_search_pages_and_paid_source(url):
    assert not allowed_url(url, broad=True)


def test_expanded_url_allows_new_public_source_and_pins_host_and_tls_name(monkeypatch):
    assert not allowed_url("https://lyrics.example/song")
    assert allowed_url("https://lyrics.example/song", broad=True)
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("1.1.1.1", 443))
        ],
    )
    url, headers, extensions = pinned_request("https://lyrics.example/song")
    assert url == "https://1.1.1.1/song"
    assert headers == {"Host": "lyrics.example"}
    assert extensions == {"sni_hostname": "lyrics.example"}


@pytest.mark.parametrize(
    "addresses", [["127.0.0.1"], ["169.254.169.254"], ["::1"], ["1.1.1.1", "10.0.0.1"]]
)
def test_private_or_mixed_dns_addresses_are_rejected(monkeypatch, addresses):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 443))
            for address in addresses
        ],
    )
    with pytest.raises(SourceError):
        pinned_request("https://lyrics.example/song")


def test_public_fetch_uses_pinned_address_and_never_forwards_cookies(monkeypatch):
    seen = []

    def handler(request):
        seen.append(request)
        if request.url.path == "/robots.txt":
            return httpx.Response(
                200,
                text="User-agent: *\nAllow: /",
                headers={"set-cookie": "test=private"},
            )
        data = {
            "@type": "MusicRecording",
            "name": "Example",
            "byArtist": {"name": "Singer"},
            "inLanguage": "en",
        }
        return httpx.Response(
            200,
            text='<script type="application/ld+json">' + json.dumps(data) + "</script>",
            headers={"content-type": "text/html"},
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(
        "app.language_llm_sources.httpx.Client", lambda **kwargs: client
    )
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("1.1.1.1", 443))
        ],
    )
    import threading

    p = LanguageSourceVerifier(broad=True, relaxed=True).verify(
        track(), "https://lyrics.example/song", threading.Event()
    )
    assert p["language"] == "en"
    assert all(
        r.url.host == "1.1.1.1" and r.headers["host"] == "lyrics.example" for r in seen
    )
    assert all("cookie" not in r.headers for r in seen)
    assert "text" not in p


@pytest.mark.parametrize("status", [403, 404, 429])
def test_verifier_preserves_http_error_outcome(monkeypatch, status):
    def handler(request):
        return (
            httpx.Response(200, text="User-agent: *\nAllow: /")
            if request.url.path == "/robots.txt"
            else httpx.Response(status)
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(
        "app.language_llm_sources.httpx.Client", lambda **kwargs: client
    )
    import threading

    with pytest.raises(SourceError) as error:
        LanguageSourceVerifier().verify(
            track(),
            "https://www.vagalume.com.br/singer/example.html",
            threading.Event(),
        )
    assert error.value.http_status == status
    assert error.value.outcome == (
        "request_blocked" if status in {403, 429} else "unavailable"
    )


@pytest.mark.parametrize("status", [404, 410])
def test_missing_source_is_cached_without_failing_the_track(
    tmp_path, monkeypatch, status
):
    from app.models import Setting

    service = setup(tmp_path)
    calls = []
    url = "https://www.vagalume.com.br/singer/example.html"
    monkeypatch.setattr(
        CodexLanguageClient,
        "research",
        lambda *args: ({"language": "und", "sources": [url]}, {"requests": 1}),
    )

    def verify(*args):
        calls.append(url)
        raise SourceError("unavailable", "Missing page", http_status=status)

    monkeypatch.setattr(LanguageSourceVerifier, "verify", verify)
    workflow = prepare(service)
    workflow.run()
    assert not workflow.failed
    with service.db.session() as session:
        assert not llm_pending(session)
        cache = session.get(Setting, "language_research:" + track().uri).value
        assert cache["checked"][url] is None
        assert session.get(Track, track().uri).language == "und"
    prepare(service).run()
    assert calls == [url]


def test_primary_then_expanded_search_and_personal_decision(tmp_path, monkeypatch):
    service = setup(tmp_path)
    calls = []

    def research(self, t, model, effort, cancel, stop, report, broad=False):
        calls.append(broad)
        return {
            "language": "es",
            "sources": ["https://lyrics.example/song"] if broad else [],
        }, {"requests": 1, "model": "researcher"}

    monkeypatch.setattr(CodexLanguageClient, "research", research)
    monkeypatch.setattr(
        LanguageSourceVerifier, "verify", lambda self, t, url, cancel: proof(url)
    )
    prepare(service).run()
    with service.db.session() as session:
        assert session.get(Track, track().uri).language == "en"
        assert session.get(LanguageDecision, track().uri).state == "personal"
        source = session.scalar(
            select(Evidence).where(Evidence.provider == "codex_language")
        )
        assert [s["tier"] for s in source.payload["search_tiers"]] == [
            "primary",
            "expanded_web",
        ]
        assert source.payload["llm_candidate"] == "es"
        assert source.payload["language"] == "en"
        assert not llm_pending(session)
    assert calls == [False, True]


def test_old_completed_primary_query_is_not_repeated(tmp_path, monkeypatch):
    service = setup(tmp_path)
    calls = []
    with service.db.session() as session:
        session.add(
            Evidence(
                track_uri=track().uri,
                provider="codex_language",
                error="",
                payload={
                    "matched": False,
                    "llm_version": "codex-language-1",
                    "llm_candidate": "und",
                    "verified_sources": [],
                    "_identity": recording_key(track()),
                },
            )
        )

    def research(self, t, model, effort, cancel, stop, report, broad=False):
        calls.append(broad)
        return {"language": "und", "sources": []}, {"requests": 1}

    monkeypatch.setattr(CodexLanguageClient, "research", research)
    prepare(service).run()
    assert calls == [True]


def test_reader_failure_reuses_completed_discovery_on_resume(tmp_path, monkeypatch):
    service = setup(tmp_path)
    calls = []
    reading = []

    def research(self, t, model, effort, cancel, stop, report, broad=False):
        calls.append(broad)
        return {
            "language": "und",
            "sources": ["https://lyrics.example/song"] if broad else [],
        }, {"requests": 1}

    def verify(self, t, url, cancel):
        reading.append(url)
        if len(reading) == 1:
            raise SourceError("unavailable", "Temporary outage")
        return proof(url)

    monkeypatch.setattr(CodexLanguageClient, "research", research)
    monkeypatch.setattr(LanguageSourceVerifier, "verify", verify)
    prepare(service).run()
    with service.db.session() as session:
        assert len(llm_pending(session)) == 1
    prepare(service).run()
    assert calls == [False, True]
    assert len(reading) == 2
    with service.db.session() as session:
        assert session.get(Track, track().uri).language == "en"


def test_three_reader_failures_skip_track_without_pausing_all(tmp_path, monkeypatch):
    service = setup(tmp_path)
    failures = []
    monkeypatch.setattr(
        CodexLanguageClient,
        "research",
        lambda *args: (
            {
                "language": "und",
                "sources": [
                    "https://lrclib.net/api/get/1",
                    "https://lrclib.net/api/get/2",
                    "https://lrclib.net/api/get/3",
                ],
            },
            {"requests": 1},
        ),
    )

    def verify(*args):
        failures.append(True)
        raise SourceError("unavailable", "Temporary outage")

    monkeypatch.setattr(LanguageSourceVerifier, "verify", verify)
    prepare(service).run()
    assert len(failures) == 3
    assert not service.enricher.provider_events["codex_language"].is_set()
    with service.db.session() as session:
        assert session.get(Track, track().uri).language == "und"


def test_discovery_prompt_exposes_candidates_and_expanded_search():
    primary, broad = prompt_for(track()), prompt_for(track(), True)
    assert (
        "candidate" in primary
        and "all credited artists and recording version must match" not in primary
    )
    assert "google.com/search?" in broad
    assert "NOT restricted" in broad
