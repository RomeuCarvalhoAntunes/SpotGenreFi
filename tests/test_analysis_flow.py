"""Orientação do fluxo por estado real do catálogo, sem consultas remotas."""

import re
import time
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.analysis_flow import analysis_flow
from app.config import Settings
from app.db import get_setting, set_setting
from app.language_workflow import protected_digest
from app.main import create_app
from app.models import CalibrationItem, CalibrationSample, Track
from app.providers import DEFAULT_ANALYSIS_PROVIDERS


def stats(**changes):
    return {"connected": True, "busy": False, "job": None, "execution": {}, **changes}


def finish(service):
    deadline = time.monotonic() + 5
    while service.work_lock.locked() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert not service.work_lock.locked()


def test_language_guidance_uses_catalog_only_and_does_not_modify_data(tmp_path):
    app = create_app(Settings(tmp_path))
    with app.state.db.session() as session:
        session.add_all(
            [
                Track(uri="domain:known", title="Known", language="en"),
                Track(uri="domain:pending", title="Pending"),
                Track(uri="spotify:local:deferred", title="Deferred", local=True),
            ]
        )
        session.flush()
        before = protected_digest(session)
        flow = analysis_flow(session, stats())
        assert flow["summary"]["total"] == 2
        assert flow["summary"]["identified"] == 1
        assert flow["summary"]["language_pending"] == 1
        assert flow["next"]["href"] == "/languages"
        assert protected_digest(session) == before


def test_running_and_quota_paused_sessions_offer_different_actions(tmp_path):
    app = create_app(Settings(tmp_path))
    with app.state.db.session() as session:
        session.add(Track(uri="domain:pending", title="Pending"))
        session.flush()
        job = SimpleNamespace(kind="classify", state="running")
        running = analysis_flow(
            session, stats(busy=True, job=job, execution={"language_task": "llm"})
        )
        assert running["next"]["href"] == "#session-panel"
        assert not running["session"]["can_resume"]
        job.state = "stopped"
        paused = analysis_flow(
            session,
            stats(
                job=job,
                execution={
                    "language_task": "llm",
                    "providers": {"codex_language": {"outcome": "rate_limit"}},
                },
            ),
        )
        assert paused["next"]["href"] == "/languages"
        assert paused["session"]["quota_paused"]
        assert not paused["session"]["can_resume"]
        stopped = analysis_flow(
            session, stats(job=job, execution={"collect_only": True})
        )
        assert stopped["session"]["can_resume"]


def test_calibration_then_classification_then_manual_review(tmp_path):
    app = create_app(Settings(tmp_path))
    with app.state.db.session() as session:
        for i in range(50):
            session.add(
                Track(
                    uri=f"domain:{i}",
                    title=f"Track {i}",
                    language="en",
                    status="pending" if i == 0 else "confirmed",
                    genre_id=None if i == 0 else "pop-int",
                )
            )
        session.flush()
        assert analysis_flow(session, stats())["next"]["href"] == "/calibration"
        session.add(CalibrationSample(id=1))
        session.flush()
        for i in range(50):
            session.add(
                CalibrationItem(
                    sample_id=1,
                    track_uri=f"domain:{i}",
                    partition="training" if i < 30 else "validation",
                    genre_id="pop-int",
                    language="en",
                    reviewed_at="2026-12-24T00:00:00+00:00",
                )
            )
        session.flush()
        assert (
            analysis_flow(session, stats())["next"]["href"]
            == "/analysis/classification"
        )
        set_setting(session, "cataloguing_last_run", {"evaluated": 50})
        assert analysis_flow(session, stats())["next"]["href"] == "/analysis/review"
        track = session.get(Track, "domain:0")
        track.status, track.genre_id = "confirmed", "pop-int"
        session.flush()
        assert analysis_flow(session, stats())["next"]["href"] == "/playlists"


def test_ready_catalog_does_not_force_a_new_calibration(tmp_path):
    app = create_app(Settings(tmp_path))
    with app.state.db.session() as session:
        session.add(
            Track(
                uri="domain:ready",
                title="Ready",
                language="en",
                status="confirmed",
                genre_id="pop-int",
            )
        )
        session.flush()
        assert analysis_flow(session, stats())["next"]["href"] == "/playlists"


def test_playlist_operation_is_not_presented_as_music_collection(tmp_path):
    app = create_app(Settings(tmp_path))
    with app.state.db.session() as session:
        session.add(Track(uri="domain:pending", title="Pending"))
        session.flush()
        flow = analysis_flow(
            session, stats(busy=True, job=SimpleNamespace(kind="sync", state="running"))
        )
        assert flow["next"]["href"] == "/playlists"
        assert not flow["session"]["visible"]


def test_collection_uses_all_sources_despite_saved_preferences(tmp_path):
    app = create_app(Settings(tmp_path))
    service = app.state.service
    with service.db.session() as session:
        set_setting(session, "analysis_source_preferences", {"providers": ["lastfm"]})
    service.start("classify", selection={"uris": []}, collect_only=True)
    finish(service)
    assert set(service.execution["providers"]) == set(DEFAULT_ANALYSIS_PROVIDERS)
    with TestClient(app) as client:
        page = client.get("/analysis")
        token = re.search(r'name="csrf-token" content="([^"]+)"', page.text)[1]
        response = client.post(
            "/jobs/classify",
            data={
                "csrf": token,
                "collect_only": "1",
                "providers_present": "1",
                "providers": ["lastfm"],
                "scope": "all",
            },
            follow_redirects=False,
        )
        assert response.status_code == 303
        finish(service)
        with service.db.session() as session:
            assert get_setting(session, "analysis_source_preferences")["providers"] == [
                "lastfm"
            ]
        live = client.get("/api/progress?analysis=1").json()
        assert (
            "analysis_flow" in live and live["analysis_flow"]["summary"]["total"] == 0
        )
    service.start("classify", selection={"uris": []}, collect_only=True)
    finish(service)
    assert set(service.execution["providers"]) == set(DEFAULT_ANALYSIS_PROVIDERS)
