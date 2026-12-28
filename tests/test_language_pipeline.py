from sqlalchemy import select
from app.config import Settings
from app.db import get_setting
from app.main import create_app
from app.models import Track, Job, Evidence
from app.jobs import OperationStopped, SourceStopped
from app.language_pipeline import LanguagePipeline, STAGES
from app.language_decisions import apply_language
from app.language_source_audit import source_coverage
from app.language_workflow import protected_digest
import pytest
import re
from fastapi.testclient import TestClient


def setup(tmp_path):
    service = create_app(Settings(tmp_path)).state.service
    with service.db.session() as session:
        session.add(Job(id="pipeline", kind="classify"))
        session.add(
            Track(
                uri="domain:pending",
                title="Example",
                artists=[{"name": "Singer"}],
                genre_id="mpb",
                album_date="2001",
            )
        )
        session.add(Track(uri="domain:known", title="Known", language="pt"))
        session.add(Track(uri="spotify:local:example", title="Local", local=True))
    return service


def isolate(monkeypatch, seen):
    for key, _ in STAGES:

        def stage(self, name=key):
            seen.append(name)
            return {"state": "done"}

        monkeypatch.setattr(LanguagePipeline, key + "_stage", stage)


def test_pending_tracks_move_through_ordered_stages_and_title_is_always_last(
    tmp_path, monkeypatch
):
    service = setup(tmp_path)
    seen = []
    isolate(monkeypatch, seen)
    with service.db.session() as session:
        before = protected_digest(session)
    LanguagePipeline(service, "pipeline").run()
    assert seen == [key for key, _ in STAGES]
    assert seen[-1] == "title" and service.execution["defer_title_fallback"]
    with service.db.session() as session:
        report = get_setting(session, "language_report:pipeline")
        assert report["selected"] == 1 and report["changed"] == 0
        assert report["stages"][-1]["after"] == 1
        assert protected_digest(session) == before
        assert session.get(Track, "domain:known").language == "pt"


def test_track_resolved_by_one_source_never_reaches_later_sources(
    tmp_path, monkeypatch
):
    service = setup(tmp_path)
    seen = []
    isolate(monkeypatch, seen)

    def resolve(self):
        seen.append("lrclib")
        with self.db.session() as session:
            t = session.get(Track, "domain:pending")
            e = Evidence(
                track_uri=t.uri,
                provider="lrclib",
                payload={
                    "matched": True,
                    "scope": "song",
                    "language": "en",
                    "language_analysis_version": "lyrics-3",
                },
            )
            session.add(e)
            session.flush()
            apply_language(session, t, [e], strict=True)

    monkeypatch.setattr(LanguagePipeline, "lrclib_stage", resolve)
    LanguagePipeline(service, "pipeline").run()
    assert seen == ["saved", "lrclib"]
    with service.db.session() as session:
        report = get_setting(session, "language_report:pipeline")
        assert report["changed"] == 1 and report["protected_fields_preserved"]


def test_source_pause_keeps_later_fallbacks_but_global_stop_prevents_them(
    tmp_path, monkeypatch
):
    service = setup(tmp_path)
    seen = []
    isolate(monkeypatch, seen)

    def pause(self):
        seen.append("web")
        raise SourceStopped()

    monkeypatch.setattr(LanguagePipeline, "web_stage", pause)
    LanguagePipeline(service, "pipeline").run()
    assert seen[-2:] == ["artist", "title"]
    with service.db.session() as session:
        report = get_setting(session, "language_report:pipeline")
        assert report["finished"]
        assert (
            next(s for s in report["stages"] if s["key"] == "web")["state"] == "paused"
        )
    seen.clear()
    service.cancel_event.set()
    with pytest.raises(OperationStopped):
        LanguagePipeline(service, "pipeline").run()
    assert seen == []


def test_source_audit_never_borrows_manual_or_other_source_languages(tmp_path):
    service = setup(tmp_path)
    with service.db.session() as session:
        t = session.get(Track, "domain:pending")
        t.manual_language = "pt"
        session.add(
            Evidence(
                track_uri=t.uri,
                provider="lrclib",
                payload={
                    "matched": True,
                    "language": "es",
                    "language_analysis_version": "lyrics-2",
                },
                error="",
            )
        )
    with service.db.session() as session:
        before = protected_digest(session)
        report = source_coverage(session)
        rows = {r["key"]: r for r in report["sources"]}
        assert report["total"] == 2
        assert rows["lrclib"]["identified"] == 1
        assert rows["lrclib"]["current_rules_identified"] == 0
        assert rows["genius"]["identified"] == 0
        assert protected_digest(session) == before


def test_main_language_action_starts_the_complete_pipeline_for_pending_only(
    tmp_path, monkeypatch
):
    app = create_app(Settings(tmp_path))
    service = app.state.service
    with service.db.session() as session:
        session.add(Track(uri="domain:pending", title="Example"))
        session.add(Track(uri="domain:known", title="Known", language="en"))
        session.add(Track(uri="spotify:local:example", title="Local", local=True))
    started = []
    monkeypatch.setattr(
        service, "start", lambda *args, **kwargs: started.append(kwargs)
    )
    with TestClient(app) as client:
        page = client.get("/languages")
        csrf = re.search(r'name="csrf-token" content="([^"]+)"', page.text)[1]
        result = client.post(
            "/languages/run", data={"csrf": csrf}, follow_redirects=False
        )
        assert result.status_code == 303
    assert started[0]["language_task"] == "search"
    assert started[0]["selection"]["uris"] == ["domain:pending"]


def test_step_totals_do_not_overwrite_other_sources(tmp_path):
    service = setup(tmp_path)
    service.execution["providers"] = {"lrclib": {"total": 12, "state": "done"}}
    service.source_totals(0, providers=("vagalume_language",))
    assert service.execution["providers"]["lrclib"]["total"] == 12
    assert service.execution["providers"]["vagalume_language"]["total"] == 0
    assert service.execution["providers"]["vagalume_language"]["state"] == "done"
