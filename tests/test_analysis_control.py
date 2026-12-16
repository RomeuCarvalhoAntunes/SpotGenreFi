from concurrent.futures import ThreadPoolExecutor
import threading
import time

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import event, select

from app.config import Settings
from app.db import get_setting
from app.jobs import OperationStopped, RequestGate, SourceStopped
from app.main import create_app
from app.models import Job, Track
from app.taxonomy import REFERENCES


def test_source_gate_serializes_concurrent_requests_and_supports_stop():
    gate = RequestGate(0.05)
    event = threading.Event()

    def request_time():
        gate.wait(event)
        return time.monotonic()

    with ThreadPoolExecutor(max_workers=3) as pool:
        times = sorted(pool.map(lambda _: request_time(), range(3)))
    assert all(right - left >= 0.04 for left, right in zip(times, times[1:]))
    event.set()
    with pytest.raises(OperationStopped):
        gate.wait(event)
    event.clear()
    source = threading.Event()
    source.set()
    with pytest.raises(SourceStopped):
        gate.wait(event, source)


def test_empty_selection_job_uses_real_pipeline_without_remote_queries(tmp_path):
    app = create_app(Settings(tmp_path / "catalog"))
    service = app.state.service
    job_id = service.start("classify", selection={"liked": False, "playlists": []})
    deadline = time.monotonic() + 5
    while service.work_lock.locked() and time.monotonic() < deadline:
        time.sleep(0.02)
    assert not service.work_lock.locked()
    with app.state.db.session() as session:
        job = session.get(Job, job_id)
        assert job.state == "done"
        assert job.processed == job.total == 0
        assert get_setting(session, "job:" + job_id)["active"] == {}


def test_library_popup_and_track_tabs_use_catalog_without_remote_access(tmp_path):
    app = create_app(Settings(tmp_path / "catalog"))
    # URI confirmada pelo usuário: registro local, sem retorno de API simulado.
    uri = REFERENCES[0]["uri"]
    with app.state.db.session() as session:
        session.add(
            Track(
                uri=uri,
                title=uri,
                genre_id=REFERENCES[0]["genre"],
                language="en",
                status="confirmed",
            )
        )
    with TestClient(app) as client:
        assert client.get("/library/source/liked").status_code == 400
        popup = client.get("/music-details", params={"uri": uri})
        assert popup.status_code == 200
        assert 'role="tablist"' in popup.text
        assert "Ouvir no Spotify" in popup.text
        assert "https://open.spotify.com/track/" + uri.rsplit(":", 1)[-1] in popup.text
        assert "Classificação" in popup.text and "Detalhes" in popup.text
        assert client.get("/analysis").status_code == 200
        assert client.get("/library/source/not-accessible").status_code == 400
    with app.state.db.session() as session:
        assert len(list(session.scalars(select(Track)))) == 1


def test_buffered_query_events_flush_all_counts_on_completion(tmp_path):
    app = create_app(Settings(tmp_path))
    service = app.state.service
    service.running_job = "domain-buffered"
    service.execution = {
        "providers": {"lastfm": {"done": 0, "errors": 0, "total": 200}}
    }
    service._publish_execution()
    updates = []

    def count_updates(connection, cursor, statement, parameters, context, executemany):
        if statement.startswith("UPDATE settings"):
            updates.append(statement)

    event.listen(app.state.db.engine, "before_cursor_execute", count_updates)
    track = Track(uri="local:journal", title="Domain")
    for i in range(200):
        service.query_event("lastfm:domain", track, "lastfm", "cached", str(i))
        service.source_result("lastfm", "cached")
    with app.state.db.session() as session:
        saved = get_setting(session, "job:domain-buffered")
    assert saved["providers"]["lastfm"]["state"] == "done"
    assert saved["providers"]["lastfm"]["cached"] == 200
    assert len(saved["events"]) == 200
    assert saved["events"][-1]["message"] == "199"
    assert len(updates) < 20
    event.remove(app.state.db.engine, "before_cursor_execute", count_updates)
    app.state.db.engine.dispose()


def test_dashboard_shows_live_events_before_disk_checkpoint(tmp_path):
    app = create_app(Settings(tmp_path))
    service = app.state.service
    with app.state.db.session() as session:
        session.add(Job(id="domain-live", kind="classify", state="running"))
    service.running_job = "domain-live"
    service.execution = {"providers": {}, "active": {}}
    service._publish_execution()
    track = Track(uri="local:live", title="Domain")
    service.query_event("lastfm:domain", track, "lastfm", "request", "Atual")
    with app.state.db.session() as session:
        checkpoint = get_setting(session, "job:domain-live")
    assert "events" not in checkpoint
    assert service.dashboard()["execution"]["events"][-1]["message"] == "Atual"
    app.state.db.engine.dispose()


def test_unchanged_progress_does_not_rewrite_checkpoint(tmp_path):
    app = create_app(Settings(tmp_path))
    service = app.state.service
    with app.state.db.session() as session:
        session.add(Job(id="domain-progress", kind="classify"))
    service.progress("domain-progress", processed=1, total=3)
    with app.state.db.session() as session:
        stamp = session.get(Job, "domain-progress").updated_at
    for _ in range(10):
        service.progress("domain-progress", processed=1, total=3)
    with app.state.db.session() as session:
        assert session.get(Job, "domain-progress").updated_at == stamp
    service.progress("domain-progress", processed=2)
    with app.state.db.session() as session:
        assert session.get(Job, "domain-progress").processed == 2
        assert session.get(Job, "domain-progress").total == 3
    app.state.db.engine.dispose()
