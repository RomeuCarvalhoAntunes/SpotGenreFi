import re

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.config import Settings
from app.main import create_app
from app.models import Track, Evidence, Setting


def test_disconnecting_local_session_preserves_catalog_and_backup(tmp_path):
    app = create_app(Settings(tmp_path))
    spotify = app.state.service.spotify
    spotify.tokens.write({"refresh_token": "domain-authorization"})
    with app.state.db.session() as session:
        session.add(
            Track(
                uri="local:manual",
                title="Editorial decision",
                status="confirmed",
                genre_id="mpb",
                language="pt-BR",
            )
        )
        session.flush()
        session.add(
            Evidence(
                track_uri="local:manual",
                provider="editorial",
                payload={"matched": True},
            )
        )
        session.add(Setting(key="oauth:pending", value={"state": "domain-flow"}))
    backup = app.state.db.backup()
    with TestClient(app) as client:
        assert client.post("/auth/disconnect").status_code == 403
        assert spotify.connected
        page = client.get("/calibration")
        token = re.search(r'name="csrf-token" content="([^"]+)"', page.text)[1]
        response = client.post("/auth/disconnect", data={"csrf": token})
        assert response.status_code == 200
        assert not spotify.connected
        assert "Conectar Spotify" in response.text
    with app.state.db.session() as session:
        assert session.get(Track, "local:manual").status == "confirmed"
        assert session.scalar(select(Evidence)) is not None
        assert session.get(Setting, "oauth:pending") is None
    assert backup.is_file()
