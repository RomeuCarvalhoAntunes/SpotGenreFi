from types import SimpleNamespace
import pytest
from sqlalchemy import select
from app.config import Settings
from app.db import set_setting, get_setting
from app.evidence import SourceError
from app.language_llm_client import CodexLanguageClient
from app.main import create_app
from app.models import Track, Evidence, SourceAttempt, Job
from app.title_semantics import (
    cache_key,
    cached_title_result,
    prepare_title_semantics,
    SEMANTIC_VERSION,
)
from app.track_data import recording_key
from tests.test_title_languages import seed
from tests.test_collection_workflow import wait_for_job


def test_title_model_has_no_artist_context_or_browsing(monkeypatch):
    captured = {}

    def request(self, prompt, schema, *args, **kwargs):
        captured.update(prompt=prompt, options=kwargs)
        return {"items": [{"id": "a", "language": "en"}]}, {"requests": 1}

    monkeypatch.setattr(CodexLanguageClient, "_request", request)
    values, _ = CodexLanguageClient(None).classify_titles(
        [{"id": "a", "title": "Love"}], "model", "low", None, None, None
    )
    assert values == {"a": "en"} and captured["options"]["browse"] is False
    assert "TITLE TEXT ONLY" in captured["prompt"]
    assert "lyrics" in captured["prompt"] and "No browsing" in captured["prompt"]


@pytest.mark.parametrize(
    "items",
    [
        [{"id": "x", "language": "en"}],
        [{"id": "a", "language": "en"}, {"id": "a", "language": "pt"}],
        [{"id": "a", "language": "invalid-code"}],
    ],
)
def test_incomplete_duplicate_or_unknown_title_model_results_are_rejected(
    monkeypatch, items
):
    monkeypatch.setattr(
        CodexLanguageClient, "_request", lambda *args, **kwargs: ({"items": items}, {})
    )
    with pytest.raises(SourceError):
        CodexLanguageClient(None).classify_titles(
            [{"id": "a", "title": "Love"}], "", "", None, None, None
        )


def test_cached_semantics_apply_personal_language_without_network(tmp_path):
    service = create_app(Settings(tmp_path)).state.service
    seed(service)
    with service.db.session() as session:
        track = session.scalar(select(Track))
        track.title = "Love"
        for e in session.scalars(select(Evidence)):
            e.payload = {**e.payload, "_identity": recording_key(track)}
            if e.provider == "vagalume_language":
                from app.language_web import candidate_url

                e.payload = {**e.payload, "query_url": candidate_url(track)}
        set_setting(
            session,
            cache_key(track.title),
            {
                "version": SEMANTIC_VERSION,
                "title_language": "en",
                "model": "included-model",
            },
        )
    job = service.start(
        "classify", providers=["lastfm"], collect_only=True, title_fallback=True
    )
    wait_for_job(service, job)
    with service.db.session() as session:
        track = session.scalar(select(Track))
        assert track.language == "en" and track.genre_id is None
        e = session.scalar(
            select(Evidence).where(Evidence.provider == "title_language")
        )
        assert e.payload["method"] == "title_text_semantics" and e.payload["inferred"]
        assert e.payload["semantic_model"] == "included-model"
        assert cached_title_result(session, "LOVE")["language"] == "en"


def test_semantics_deduplicates_titles_and_caches_negative_results(
    tmp_path, monkeypatch
):
    service = create_app(Settings(tmp_path)).state.service
    seed(service, 2)
    with service.db.session() as session:
        for track in session.scalars(select(Track)):
            track.title = "Love"
        session.add(Job(id="titles", kind="classify"))
    service.codex_account.home.mkdir(parents=True)
    (service.codex_account.home / "auth.json").write_text("{}")
    service.running_job = "titles"
    service.execution = {"selection": None}
    calls = []

    def classify(self, titles, *args):
        calls.append(titles)
        assert len(titles) == 1
        return {titles[0]["id"]: "und"}, {"requests": 1, "model": "test-model"}

    monkeypatch.setattr(CodexLanguageClient, "classify_titles", classify)
    prepare_title_semantics(service, "titles")
    prepare_title_semantics(service, "titles")
    assert len(calls) == 1
    with service.db.session() as session:
        assert get_setting(session, cache_key("Love"))["title_language"] == "und"
        assert (
            session.scalar(
                select(SourceAttempt.request_count).where(
                    SourceAttempt.provider == "title_semantics"
                )
            )
            == 1
        )
        assert cached_title_result(session, "Love") is None


def test_model_quota_error_preserves_pending_titles_without_charging(
    tmp_path, monkeypatch
):
    service = create_app(Settings(tmp_path)).state.service
    seed(service)
    with service.db.session() as session:
        session.scalar(select(Track)).title = "Love"
        session.add(Job(id="unused", kind="classify"))
    service.codex_account.home.mkdir(parents=True)
    (service.codex_account.home / "auth.json").write_text("{}")
    service.execution = {}
    monkeypatch.setattr(
        CodexLanguageClient,
        "classify_titles",
        lambda *args: (_ for _ in ()).throw(
            SourceError("rate_limit", "Included quota reached")
        ),
    )
    prepare_title_semantics(service, "unused")
    assert service.execution["title_semantics"]["outcome"] == "rate_limit"
    with service.db.session() as session:
        assert not get_setting(session, cache_key("Love"))
