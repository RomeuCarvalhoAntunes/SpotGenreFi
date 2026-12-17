import re

from fastapi.testclient import TestClient

from app.config import Settings
from app.db import bump
from app.main import create_app
from app.models import Preview, Track


def csrf(client, path="/tracks"):
    response = client.get(path)
    assert response.status_code == 200
    return re.search(r'name="csrf-token" content="([^"]+)"', response.text)[1]


def test_bulk_language_preview_and_stale_guard(tmp_path):
    app = create_app(Settings(tmp_path))
    db = app.state.db
    with db.session() as session:
        session.add(
            Track(uri="local:pt-route", title="Domain language route", language="pt")
        )
    with TestClient(app) as client:
        token = csrf(client, "/review/portuguese")
        response = client.post(
            "/review/portuguese/preview",
            data={"csrf": token, "all": "1"},
            follow_redirects=False,
        )
        assert response.status_code == 303
        location = response.headers["location"]
        assert client.get(location).status_code == 200
        preview_id = location.rsplit("/", 1)[-1]
        with db.session() as session:
            bump(session, taxonomy=True)
        assert (
            client.post(
                "/review/portuguese/confirm/" + preview_id, data={"csrf": token}
            ).status_code
            == 400
        )
        response = client.post(
            "/review/portuguese/preview",
            data={"csrf": token, "all": "1"},
            follow_redirects=False,
        )
        preview_id = response.headers["location"].rsplit("/", 1)[-1]
        response = client.post(
            "/review/portuguese/confirm/" + preview_id, data={"csrf": token}
        )
        assert response.status_code == 200
    with db.session() as session:
        assert session.get(Track, "local:pt-route").manual_language == "pt-BR"
        assert session.get(Preview, preview_id).state == "done"
