import json
from pathlib import Path
import re
import sys
import threading
import time

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select

from app.codex_account import CodexAccount, worker_environment
from app.config import Settings
from app.evidence import SourceError
from app.jobs import OperationStopped
from app.language_llm import LLMLanguageWorkflow, llm_pending
from app.language_llm_client import CodexLanguageClient, LLM_VERSION
from app.language_llm_sources import VERIFIER_VERSION, allowed_url, verified_document
from app.language_workflow import protected_digest
from app.main import create_app
from app.models import Evidence, Job, Track
from app.models import LanguageDecision


def sample():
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
        session.add(sample())
        session.add(
            Track(uri="spotify:track:" + "b" * 22, title="Known", language="es")
        )
        session.add(
            Track(
                uri="spotify:local:Artist:Album:Local:180", title="Deferred", local=True
            )
        )
    return app, service


def prepare(service):
    identity = "c" * 32
    with service.db.session() as session:
        session.add(Job(id=identity, kind="classify"))
    service.running_job = identity
    service.execution = {
        "language_task": "llm",
        "providers": {"codex_language": {"done": 0, "errors": 0}},
    }
    return LLMLanguageWorkflow(service, identity)


@pytest.mark.parametrize(
    "url",
    [
        "http://lrclib.net/api/get/1",
        "https://localhost/",
        "https://127.0.0.1/",
        "https://lrclib.net.evil.test/api/get/1",
        "https://lrclib.net@evil.test/api/get/1",
        "https://lrclib.net:123/api/get/1",
        "file:///etc/passwd",
        "https://lrclib.net/api/get/1?redirect=x",
        "https://genius.com/example",
        "https://www.letras.mus.br/singer/example/traducao.html",
        "https://www.vagalume.com.br/singer/traducao.html",
    ],
)
def test_only_known_original_source_urls_are_fetchable(url):
    assert not allowed_url(url)


def test_metadata_must_belong_to_the_same_recording_and_not_webpage():
    def html(kind, **changes):
        data = {
            "@type": kind,
            "name": "Example",
            "byArtist": {"name": "Singer"},
            "inLanguage": "en",
            **changes,
        }
        return (
            '<html lang="pt"><script type="application/ld+json">'
            + json.dumps(data)
            + "</script></html>"
        )

    url = "https://www.letras.mus.br/singer/example/"
    assert verified_document(sample(), html("MusicRecording"), url)["language"] == "en"
    for data in (
        html("WebPage"),
        html("MusicAlbum"),
        html("MusicComposition"),
        html("MusicRecording", name="Example Live"),
        html("MusicRecording", byArtist={"name": "Different"}),
    ):
        assert verified_document(sample(), data, url) is None


def test_lrclib_record_id_version_and_duration_must_match():
    data = {
        "id": 123,
        "trackName": "Example",
        "artistName": "Singer",
        "duration": 180,
        "instrumental": True,
    }
    url = "https://lrclib.net/api/get/123"
    assert verified_document(sample(), json.dumps(data), url)["language"] == "zxx"
    for changes in (
        {"id": 124},
        {"duration": 200},
        {"trackName": "Example (Live)"},
        {"artistName": "Other"},
    ):
        assert verified_document(sample(), json.dumps({**data, **changes}), url) is None


def test_llm_guess_without_proof_is_cached_but_does_not_change_language(
    tmp_path, monkeypatch
):
    _, service = setup(tmp_path)
    monkeypatch.setattr(
        CodexLanguageClient,
        "research",
        lambda *args: (
            {"language": "pt-BR", "sources": []},
            {"model": "researcher", "requests": 1},
        ),
    )
    workflow = prepare(service)
    with service.db.session() as session:
        protected = protected_digest(session)
    workflow.run()
    with service.db.session() as session:
        assert session.get(Track, sample().uri).language == "und"
        assert not llm_pending(session)
        assert protected_digest(session) == protected
        data = session.scalar(
            select(Evidence).where(Evidence.provider == "codex_language")
        ).payload
        assert data["llm_candidate"] == "pt-BR"
        assert not data["llm_verified"]
        assert data["llm_version"] == LLM_VERSION
        assert data["verifier_version"] == VERIFIER_VERSION


def test_verified_language_only_updates_language_and_never_stores_lyrics(
    tmp_path, monkeypatch
):
    _, service = setup(tmp_path)
    monkeypatch.setattr(
        CodexLanguageClient,
        "research",
        lambda *args: (
            {"language": "es", "sources": ["https://lrclib.net/api/get/123"]},
            {"requests": 1, "model": "researcher"},
        ),
    )
    monkeypatch.setattr(
        "app.language_research.LanguageSourceVerifier.verify",
        lambda *args: {
            "language": "en",
            "url": "https://lrclib.net/api/get/123",
            "content_hash": "hash",
            "verification_method": "lyrics_detector",
        },
    )
    workflow = prepare(service)
    with service.db.session() as session:
        protected = protected_digest(session)
    workflow.run()
    with service.db.session() as session:
        assert session.get(Track, sample().uri).language == "en"
        assert session.get(Track, "spotify:track:" + "b" * 22).language == "es"
        assert (
            session.get(Track, "spotify:local:Artist:Album:Local:180").language == "und"
        )
        assert protected_digest(session) == protected
        data = session.scalar(
            select(Evidence).where(Evidence.provider == "codex_language")
        ).payload
        assert data["llm_candidate"] == "es"
        assert data["llm_verified"] is True
        assert "lyrics" not in data and "text" not in data
        assert not llm_pending(session)


def test_quota_failure_pauses_source_and_remains_retryable(tmp_path, monkeypatch):
    _, service = setup(tmp_path)

    def limited(*args):
        raise SourceError("rate_limit", "Cota atingida.")

    monkeypatch.setattr(CodexLanguageClient, "research", limited)
    workflow = prepare(service)
    with pytest.raises(OperationStopped):
        workflow.run()
    assert service.enricher.provider_events["codex_language"].is_set()
    with service.db.session() as session:
        assert len(llm_pending(session)) == 1
        assert session.get(Track, sample().uri).language == "und"


def test_conflicting_verified_sources_require_review(tmp_path, monkeypatch):
    _, service = setup(tmp_path)
    monkeypatch.setattr(
        CodexLanguageClient,
        "research",
        lambda *args: (
            {
                "language": "en",
                "sources": [
                    "https://lrclib.net/api/get/1",
                    "https://lrclib.net/api/get/2",
                ],
            },
            {"requests": 1},
        ),
    )
    monkeypatch.setattr(
        "app.language_research.LanguageSourceVerifier.verify",
        lambda self, track, url, cancel: {
            "language": "en" if url.endswith("1") else "es",
            "url": url,
        },
    )
    prepare(service).run()
    with service.db.session() as session:
        assert session.get(Track, sample().uri).language == "und"
        assert session.get(LanguageDecision, sample().uri).state == "conflict"
        assert not llm_pending(session)


def test_failed_track_does_not_stop_others_and_completed_results_do_not_expire(
    tmp_path, monkeypatch
):
    _, service = setup(tmp_path)
    other = "spotify:track:" + "c" * 22
    with service.db.session() as session:
        session.add(Track(uri=other, title="Other", artists=[{"name": "Singer"}]))
    calls = []

    def research(self, track, *args):
        calls.append(track.uri)
        if track.uri == sample().uri:
            raise SourceError("unavailable", "Fonte temporariamente indisponível.")
        return {"language": "und", "sources": []}, {"requests": 1}

    monkeypatch.setattr(CodexLanguageClient, "research", research)
    prepare(service).run()
    assert set(calls) == {sample().uri, other}
    with service.db.session() as session:
        assert [t.uri for t in llm_pending(session)] == [sample().uri]
        source = session.scalar(select(Evidence).where(Evidence.track_uri == other))
        source.fetched_at = "2000-01-01T00:00:00+00:00"
    with service.db.session() as session:
        assert [t.uri for t in llm_pending(session)] == [sample().uri]
        session.get(Track, other).title = "Different recording"
    with service.db.session() as session:
        assert {t.uri for t in llm_pending(session)} == {sample().uri, other}


def test_stop_and_resume_preserves_completed_research(tmp_path, monkeypatch):
    _, service = setup(tmp_path)
    other = "spotify:track:" + "c" * 22
    with service.db.session() as session:
        session.add(Track(uri=other, title="Other", artists=[{"name": "Singer"}]))
    calls = []

    def research(self, track, *args):
        calls.append((track.uri, args[-1]))
        if len(calls) == 1:
            service.cancel_event.set()
        return {"language": "und", "sources": []}, {"requests": 1}

    monkeypatch.setattr(CodexLanguageClient, "research", research)
    with pytest.raises(OperationStopped):
        prepare(service).run()
    assert len(calls) == 1
    service.cancel_event.clear()
    # Retoma a etapa ampliada sem repetir a descoberta primária já concluída.
    LLMLanguageWorkflow(service, service.running_job).run()
    assert len(calls) == 4 and len(set(calls)) == 4
    with service.db.session() as session:
        assert not llm_pending(session)


def test_one_blocked_page_does_not_discard_an_independent_verified_source(
    tmp_path, monkeypatch
):
    _, service = setup(tmp_path)
    monkeypatch.setattr(
        CodexLanguageClient,
        "research",
        lambda *args: (
            {
                "language": "en",
                "sources": [
                    "https://lrclib.net/api/get/1",
                    "https://lrclib.net/api/get/2",
                ],
            },
            {"requests": 1},
        ),
    )

    def verify(self, track, url, cancel):
        if url.endswith("1"):
            raise SourceError("request_blocked", "Fonte bloqueou o acesso.")
        return {"language": "en", "url": url}

    monkeypatch.setattr("app.language_research.LanguageSourceVerifier.verify", verify)
    prepare(service).run()
    with service.db.session() as session:
        assert session.get(Track, sample().uri).language == "en"
        source = session.scalar(
            select(Evidence).where(Evidence.provider == "codex_language")
        )
        assert source.payload["source_errors"] == [
            {"host": "lrclib.net", "outcome": "request_blocked"}
        ]


@pytest.mark.parametrize("selected_only", [False, True])
def test_route_starts_real_language_worker_and_reuses_completed_results(
    tmp_path, monkeypatch, selected_only
):
    app, service = setup(tmp_path)
    if selected_only:
        with service.db.session() as session:
            session.add(
                Track(uri="spotify:track:" + "z" * 22, title="Unselected pending")
            )
    monkeypatch.setattr(service.codex_account, "status", lambda: {"connected": True})
    monkeypatch.setattr(
        service.codex_account,
        "models",
        lambda: [{"id": "researcher", "efforts": ["medium"]}],
    )
    calls = []

    def research(*args):
        calls.append(args[1].uri)
        return {"language": "und", "sources": []}, {"requests": 1}

    monkeypatch.setattr(CodexLanguageClient, "research", research)
    with TestClient(app) as client:
        page = client.get("/languages")
        csrf = re.search(r'name="csrf-token" content="([^"]+)"', page.text)[1]
        data = {"csrf": csrf, "model": "researcher", "effort": "medium", "limit": "all"}
        if selected_only:
            data["uris"] = [sample().uri]
        response = client.post(
            "/languages/codex/research", data=data, follow_redirects=False
        )
        assert response.status_code == 303
        assert response.headers["location"].startswith("/analysis")
        deadline = time.monotonic() + 5
        while service.work_lock.locked() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert not service.work_lock.locked()
        assert service.execution["language_task"] == "llm"
        assert set(service.execution["providers"]) == {"codex_language"}
        assert calls == [sample().uri, sample().uri]
        assert (
            client.post("/languages/codex/research", data=data, follow_redirects=False)
            .headers["location"]
            .startswith("/languages")
        )
        assert len(calls) == 2


def fake_binary(tmp_path):
    # Simula apenas o protocolo de terceiros no teste; não há dados fictícios na aplicação.
    script = tmp_path / "codex-fixture"
    script.write_text("#!" + sys.executable + """
import json,sys,time
if "exec" in sys.argv:
    for required in ["features.plugins=false", "plugins._default.enabled=false", "skills.include_instructions=false", "skills.bundled.enabled=false", "cloud.skills.enabled=false"]:
        assert required in sys.argv, "Language worker must disable unrelated plugins and skills"
    prompt=sys.stdin.read()
    if "StopMe" in prompt:
        time.sleep(30)
    answer={"language":"und","sources":[]}
    if "Public-page blocks:" in prompt:
        assert 'web_search="disabled"' in sys.argv
        assert not any(a.startswith("tools.web_search.allowed_domains=") for a in sys.argv)
        answer={"original":False,"title_block":-1,"artist_block":-1,"title":"","artist":"","lyrics_blocks":[]}
    elif "sources are NOT restricted" in prompt:
        assert 'web_search="live"' in sys.argv
        assert not any(a.startswith("tools.web_search.allowed_domains=") for a in sys.argv)
    else:
        assert any(a.startswith("tools.web_search.allowed_domains=") for a in sys.argv)
    print(json.dumps({"type":"item.completed","item":{"type":"agent_message","text":json.dumps(answer)}}))
    print(json.dumps({"type":"turn.completed","usage":{"input_tokens":10}}))
    sys.exit(0)
connected=False
for line in sys.stdin:
    d=json.loads(line)
    if "id" not in d: continue
    m=d["method"]
    r={}
    if m=="account/read": r={"account":{"type":"chatgpt","planType":"plus"} if connected else None}
    if m=="account/login/start": r={"type":"chatgptDeviceCode","loginId":"login-test","verificationUrl":"https://auth.openai.com/codex/device","userCode":"TEST-1234"}
    if m=="account/logout": connected=False
    if m=="model/list": r={"data":[{"id":"researcher","displayName":"Researcher","isDefault":True,"supportedReasoningEfforts":[{"reasoningEffort":"medium"}],"defaultReasoningEffort":"medium"}]}
    print(json.dumps({"id":d["id"],"result":r}),flush=True)
""")
    script.chmod(0o700)
    return str(script)


def test_official_account_transport_uses_private_home_and_device_code(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("SPOTIFY_CLIENT_SECRET", "never-inherit")
    monkeypatch.setenv("OPENAI_API_KEY", "never-inherit")
    account = CodexAccount(
        Settings(data_dir=tmp_path / "data", codex_binary=fake_binary(tmp_path))
    )
    try:
        assert not account.status()["connected"]
        login = account.connect()
        assert (
            login["login"]["verificationUrl"] == "https://auth.openai.com/codex/device"
        )
        assert login["login"]["userCode"] == "TEST-1234"
        assert account.connect()["login"] == login["login"]
        assert account.home != Path.home() / ".codex"
        assert account.home.stat().st_mode & 0o777 == 0o700
        assert "OPENAI_API_KEY" not in worker_environment(account.home)
        assert "SPOTIFY_CLIENT_SECRET" not in worker_environment(account.home)
        account.disconnect()
        assert account.status()["login"] is None
    finally:
        account.close()


def test_cli_structured_result_and_cancellation(tmp_path, monkeypatch):
    account = CodexAccount(
        Settings(data_dir=tmp_path / "data", codex_binary=fake_binary(tmp_path))
    )
    monkeypatch.setattr(account, "status", lambda: {"connected": True})
    monkeypatch.setattr(account, "check_quota", lambda: None)
    client = CodexLanguageClient(account)
    cancel = threading.Event()
    result, metadata = client.research(
        sample(), "researcher", "medium", cancel, threading.Event(), lambda *args: None
    )
    assert result == {"language": "und", "sources": []}
    assert metadata["usage"] == {"input_tokens": 10}
    track = sample()
    track.title = "StopMe"
    timer = threading.Timer(0.2, cancel.set)
    timer.start()
    started = time.monotonic()
    with pytest.raises(OperationStopped):
        client.research(
            track, "researcher", "medium", cancel, threading.Event(), lambda *args: None
        )
    assert time.monotonic() - started < 4
    timer.join()


def test_expanded_search_is_unrestricted_and_block_selection_has_no_browsing(
    tmp_path, monkeypatch
):
    account = CodexAccount(
        Settings(data_dir=tmp_path / "data", codex_binary=fake_binary(tmp_path))
    )
    monkeypatch.setattr(account, "status", lambda: {"connected": True})
    monkeypatch.setattr(account, "check_quota", lambda: None)
    client = CodexLanguageClient(account)
    args = (
        sample(),
        "researcher",
        "medium",
        threading.Event(),
        threading.Event(),
        lambda *args: None,
    )
    result, _ = client.research(*args, broad=True)
    assert result == {"language": "und", "sources": []}
    selected, metadata = client.select_lyrics(args[0], [], *args[1:])
    assert selected["original"] is False
    assert selected["lyrics_blocks"] == []
    assert metadata["web_searches"] == 0


def test_included_quota_is_checked_before_starting_any_model_process(
    tmp_path, monkeypatch
):
    account = CodexAccount(Settings(data_dir=tmp_path))
    monkeypatch.setattr(account, "status", lambda: {"connected": True})
    monkeypatch.setattr(
        account,
        "rpc",
        lambda *args: {
            "rateLimits": {
                "primary": {"usedPercent": 100},
                "credits": {"hasCredits": True},
            }
        },
    )
    monkeypatch.setattr(
        "app.language_llm_client.subprocess.Popen",
        lambda *args, **kwargs: pytest.fail(
            "No model should start after the included quota is exhausted"
        ),
    )
    with pytest.raises(SourceError) as error:
        CodexLanguageClient(account).research(
            sample(),
            "researcher",
            "medium",
            threading.Event(),
            threading.Event(),
            lambda *args: None,
        )
    assert error.value.outcome == "rate_limit"


def test_connection_routes_require_csrf_and_ui_exposes_account_connection(
    tmp_path, monkeypatch
):
    app, service = setup(tmp_path)
    monkeypatch.setattr(
        service.codex_account,
        "status",
        lambda: {"connected": False, "available": True, "login": None, "error": ""},
    )
    monkeypatch.setattr(
        service.codex_account,
        "connect",
        lambda: {
            "connected": False,
            "login": {
                "verificationUrl": "https://auth.openai.com/codex/device",
                "userCode": "TEST-1234",
            },
        },
    )
    with TestClient(app) as client:
        page = client.get("/languages")
        csrf = re.search(r'name="csrf-token" content="([^"]+)"', page.text)[1]
        assert "Conectar minha conta ChatGPT" in page.text
        assert client.post("/languages/codex/connect").status_code == 403
        response = client.post("/languages/codex/connect", data={"csrf": csrf})
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        assert response.json()["login"]["userCode"] == "TEST-1234"
        assert not client.get("/languages/codex/status").json()["connected"]
