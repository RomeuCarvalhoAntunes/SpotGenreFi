import json
import time

from fastapi.testclient import TestClient

from app.analysis_report import build_report
from app.config import Settings
from app.db import get_setting, set_setting
from app.evidence import save_result
from app.main import create_app
from app.models import Job, Track


def test_report_counts_real_stored_context_separately_and_omits_track_metadata(
    tmp_path,
):
    app = create_app(Settings(tmp_path))
    job_id = "1" * 32
    with app.state.db.session() as session:
        session.add(Job(id=job_id, kind="classify", state="done", total=1, processed=1))
        session.add(
            Track(
                uri="local:domain",
                title="PRIVATE_TITLE",
                artists=[{"name": "PRIVATE_CREDIT"}],
                status="confirmed",
                genre_id="mpb",
                language="pt-BR",
            )
        )
        session.flush()
        set_setting(
            session,
            "job:" + job_id,
            {"providers": {"lastfm": {"state": "done", "cached": 0, "skipped": 0}}},
        )
        save_result(
            session,
            "local:domain",
            "lastfm",
            "matched",
            {"matched": True, "scope": "artist", "artist_tags": ["domain-context"]},
            "",
            job_id=job_id,
            metadata={"requests": 1, "http_status": 200},
        )
    with app.state.db.session() as session:
        report = build_report(session, job_id)
        assert (
            report["selected_tracks"]
            == report["processed_tracks"]
            == report["accepted_tracks"]
            == 1
        )
        assert report["providers"]["lastfm"]["recording_tags"] == 0
        assert report["providers"]["lastfm"]["artist_context"] == 1
        assert report["providers"]["lastfm"]["requests"] == 1
        serialized = json.dumps(report)
        assert "PRIVATE_TITLE" not in serialized and "PRIVATE_CREDIT" not in serialized
    app.state.db.engine.dispose()


def test_completed_pipeline_publishes_report_without_remote_queries(tmp_path):
    app = create_app(Settings(tmp_path))
    service = app.state.service
    job_id = service.start(
        "classify", selection={"uris": []}, providers=["musicbrainz"]
    )
    deadline = time.monotonic() + 5
    while service.work_lock.locked() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert not service.work_lock.locked()
    with service.db.session() as session:
        report = get_setting(session, "report:" + job_id)
        assert report["processed_tracks"] == report["selected_tracks"] == 0
        assert report["providers"]["musicbrainz"]["requests"] == 0
    with TestClient(app) as client:
        response = client.get("/analysis/report/" + job_id)
        assert response.status_code == 200
        assert "Resumo da análise" in response.text
    service.db.engine.dispose()
