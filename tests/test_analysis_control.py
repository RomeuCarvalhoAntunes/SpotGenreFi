from concurrent.futures import ThreadPoolExecutor
import threading
import time

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select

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
        assert client.get("/library/source/liked").status_code == 200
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
