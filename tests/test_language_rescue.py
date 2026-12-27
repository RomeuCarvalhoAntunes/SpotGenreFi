from sqlalchemy import select
from app.config import Settings
from app.db import get_setting
from app.main import create_app
from app.models import Track, SourceAttempt
from app.language_llm_client import CodexLanguageClient
from app.language_llm_sources import LanguageSourceVerifier
from app.language_rescue import alternative_sources
from tests.test_title_languages import seed
from tests.test_collection_workflow import wait_for_job


def test_alternatives_verify_pages_and_do_not_repeat_completed_negatives(
    tmp_path, monkeypatch
):
    service = create_app(Settings(tmp_path)).state.service
    seed(service, 2)
    calls = []

    def search(self, tracks, excluded, *args):
        calls.append("search")
        return {
            t.uri: [f"https://example.org/{i}"] if i == 0 else []
            for i, t in enumerate(tracks)
        }, {"requests": 1}

    monkeypatch.setattr(CodexLanguageClient, "research_alternatives", search)

    def verify(self, track, url, cancel):
        calls.append("verify")
        return {
            "language": "en",
            "url": url,
            "matching_rule": "title_primary_artist",
            "verification_method": "lyrics_detector",
        }

    monkeypatch.setattr(LanguageSourceVerifier, "verify", verify)
    with service.db.session() as session:
        from app.models import Job

        session.add(Job(id="alt", kind="classify"))
        uris = list(session.scalars(select(Track.uri).order_by(Track.uri)))
    result = alternative_sources(service, "alt", uris)
    assert result["changed"] == 1
    alternative_sources(service, "alt", uris)
    assert calls == ["search", "verify"]
    with service.db.session() as session:
        assert session.get(Track, uris[0]).language == "en"
        assert session.get(Track, uris[0]).genre_id is None
        assert session.get(Track, uris[1]).language == "und"
        assert get_setting(session, "alternative_research:" + uris[1])["complete"]


def test_rescue_workflow_is_language_only(tmp_path, monkeypatch):
    from app import language_rescue

    service = create_app(Settings(tmp_path)).state.service
    seed(service)
    monkeypatch.setattr(
        language_rescue,
        "lookup_recording_languages",
        lambda *args: {"selected": 0, "changed": 0, "failures": 0},
    )
    monkeypatch.setattr(
        language_rescue,
        "review_pending_lyrics",
        lambda *args: {"selected": 0, "reviewed": 0, "changed": 0, "failures": {}},
    )
    monkeypatch.setattr(
        language_rescue,
        "alternative_sources",
        lambda *args: {"selected": 1, "changed": 0, "state": "done"},
    )
    job = service.start("classify", language_task="rescue")
    wait_for_job(service, job)
    with service.db.session() as session:
        track = session.scalar(select(Track))
        assert track.genre_id is None and track.status == "pending"
        report = get_setting(session, "language_report:" + job)
        assert report["protected_fields_preserved"]
