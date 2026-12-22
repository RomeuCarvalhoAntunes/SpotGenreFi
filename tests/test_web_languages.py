import json
import re
import time
import uuid

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select

from app.config import Settings
from app.evidence import SourceError
from app.jobs import OperationStopped
from app.language_llm_client import CodexLanguageClient
from app.language_llm_sources import LanguageSourceVerifier, VERIFIER_VERSION
from app.language_web import (
    WebLanguageWorkflow,
    WEB_PROVIDER,
    candidate_url,
    web_pending,
)
from app.language_workflow import protected_digest
from app.main import create_app
from app.models import Evidence, Job, Track
from app.track_data import recording_key


def setup_web(tmp_path, monkeypatch):
    app = create_app(Settings(data_dir=tmp_path))
    service = app.state.service
    with service.db.session() as session:
        session.add(
            Track(
                uri="spotify:track:" + "a" * 22,
                title="Example",
                artists=[{"name": "Singer"}],
            )
        )
        session.add(
            Track(
                uri="spotify:track:" + "b" * 22,
                title="Other",
                artists=[{"name": "Singer"}],
            )
        )
        session.add(
            Track(uri="spotify:track:" + "c" * 22, title="Known", language="es")
        )
        session.add(
            Track(uri="spotify:local:Artist:Album:Local:180", title="Local", local=True)
        )
    monkeypatch.setattr(
        CodexLanguageClient,
        "research",
        lambda *args: pytest.fail("Direct lookup must not call a model"),
    )
    return app, service


def prepare(service):
    identity = uuid.uuid4().hex
    with service.db.session() as session:
        session.add(Job(id=identity, kind="classify"))
    service.running_job = identity
    service.execution = {
        "language_task": "web",
        "providers": {WEB_PROVIDER: {"done": 0, "errors": 0}},
    }
    return WebLanguageWorkflow(service, identity)


def proof(url, language="en"):
    return {
        "language": language,
        "url": url,
        "verification_method": "lyrics_detector",
        "verifier_version": VERIFIER_VERSION,
        "content_hash": "signature",
    }


def test_candidate_url_only_locates_and_does_not_assign_language():
    track = Track(
        uri="id", title="Canção (Ao Vivo)", artists=[{"name": "Artista Nacional"}]
    )
    assert (
        candidate_url(track)
        == "https://www.vagalume.com.br/artista-nacional/cancao-ao-vivo.html"
    )
    assert track.language is None
    assert not candidate_url(Track(uri="missing", title="Title", artists=[]))
    assert not candidate_url(
        Track(uri="injection", title="Title?redirect=https://localhost", artists=[])
    )


def test_direct_lookup_preserves_knowns_genres_and_locals_and_reuses_cache(
    tmp_path, monkeypatch
):
    _, service = setup_web(tmp_path, monkeypatch)
    calls = []

    def verify(self, track, url, cancel):
        calls.append(track.uri)
        return proof(url, "pt") if track.title == "Example" else None

    monkeypatch.setattr(LanguageSourceVerifier, "verify", verify)
    with service.db.session() as session:
        protected = protected_digest(session)
    prepare(service).run()
    with service.db.session() as session:
        assert protected_digest(session) == protected
        assert session.get(Track, "spotify:track:" + "a" * 22).language == "pt"
        assert session.get(Track, "spotify:track:" + "c" * 22).language == "es"
        assert (
            session.get(Track, "spotify:local:Artist:Album:Local:180").language == "und"
        )
        assert not web_pending(session)
        source = session.scalar(
            select(Evidence).where(
                Evidence.provider == WEB_PROVIDER,
                Evidence.track_uri == "spotify:track:" + "b" * 22,
            )
        )
        source.fetched_at = "2000-01-01T00:00:00+00:00"
        assert "lyrics" not in source.payload and "text" not in source.payload
    prepare(service).run()
    assert len(calls) == 2
    with service.db.session() as session:
        session.get(Track, "spotify:track:" + "b" * 22).title = "Changed identity"
    with service.db.session() as session:
        assert len(web_pending(session)) == 1


def test_completed_codex_research_is_preserved_and_its_page_is_reused(
    tmp_path, monkeypatch
):
    _, service = setup_web(tmp_path, monkeypatch)
    with service.db.session() as session:
        track = session.get(Track, "spotify:track:" + "a" * 22)
        old = {
            "matched": False,
            "llm_model": "researcher",
            "verified_sources": [proof(candidate_url(track))],
            "_identity": recording_key(track),
        }
        session.add(
            Evidence(
                track_uri=track.uri, provider="codex_language", payload=old, error=""
            )
        )
    monkeypatch.setattr(LanguageSourceVerifier, "verify", lambda *args: None)
    prepare(service).run()
    with service.db.session() as session:
        assert session.get(Track, "spotify:track:" + "a" * 22).language == "en"
        existing = session.scalar(
            select(Evidence).where(Evidence.provider == "codex_language")
        )
        assert existing.payload == old
        direct = session.scalar(
            select(Evidence).where(
                Evidence.provider == WEB_PROVIDER,
                Evidence.track_uri == existing.track_uri,
            )
        )
        assert direct.payload["source_family"] == "vagalume"
        assert direct.payload["method"] == "public_page"


@pytest.mark.parametrize(
    "error",
    [
        SourceError("unavailable", "Not found", http_status=404),
        SourceError("invalid_response", "No valid redirect"),
    ],
)
def test_missing_candidate_page_is_cached_without_guessing(
    tmp_path, monkeypatch, error
):
    _, service = setup_web(tmp_path, monkeypatch)

    def missing(*args):
        raise error

    monkeypatch.setattr(LanguageSourceVerifier, "verify", missing)
    prepare(service).run()
    with service.db.session() as session:
        assert not web_pending(session)
        assert session.get(Track, "spotify:track:" + "a" * 22).language == "und"


def test_access_block_pauses_source_and_remains_retryable(tmp_path, monkeypatch):
    _, service = setup_web(tmp_path, monkeypatch)
    calls = []

    def blocked(*args):
        calls.append(True)
        raise SourceError("request_blocked", "Source blocked access", http_status=403)

    monkeypatch.setattr(LanguageSourceVerifier, "verify", blocked)
    with pytest.raises(OperationStopped):
        prepare(service).run()
    assert len(calls) == 1
    assert service.enricher.provider_events[WEB_PROVIDER].is_set()
    with service.db.session() as session:
        assert len(web_pending(session)) == 2


def test_direct_action_works_without_chatgpt_and_does_not_repeat(tmp_path, monkeypatch):
    app, service = setup_web(tmp_path, monkeypatch)
    monkeypatch.setattr(
        service.codex_account,
        "status",
        lambda: pytest.fail("Direct lookup must not require ChatGPT login"),
    )
    monkeypatch.setattr(
        LanguageSourceVerifier, "verify", lambda self, track, url, cancel: proof(url)
    )
    with TestClient(app) as client:
        page = client.get("/languages")
        assert "fontes diretas · sem usar cota" in page.text
        csrf = re.search(r'name="csrf-token" content="([^"]+)"', page.text)[1]
        assert (
            client.post(
                "/languages/lookup-web", data={"csrf": csrf}, follow_redirects=False
            )
            .headers["location"]
            .startswith("/analysis")
        )
        deadline = time.monotonic() + 5
        while service.work_lock.locked() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert not service.work_lock.locked()
        assert set(service.execution["providers"]) == {WEB_PROVIDER}
        assert (
            client.post(
                "/languages/lookup-web", data={"csrf": csrf}, follow_redirects=False
            )
            .headers["location"]
            .startswith("/languages")
        )
