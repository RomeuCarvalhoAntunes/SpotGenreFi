import re

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.config import Settings
from app.main import create_app
from app.models import Track, Evidence, Setting


def test_disconnecting_local_session_removes_account_data_and_backup(tmp_path):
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
        stats = client.get("/api/progress").json()
        assert stats["account"] == {} and stats["job"] is None
        assert (
            stats["total"] == stats["spotify_liked"] == stats["spotify_playlists"] == 0
        )
        assert stats["unique_tracks"] == stats["possible_duplicates"] == 0
        assert stats["playlists"] == []
        library = client.get("/library")
        assert "data-source-card" not in library.text
        assert "source-selection-form" not in library.text
    with app.state.db.session() as session:
        assert session.get(Track, "local:manual") is None
        assert session.scalar(select(Evidence)) is None
        assert session.get(Setting, "oauth:pending") is None
    assert not backup.exists()


def test_startup_without_authorization_removes_previous_account_data(tmp_path):
    settings = Settings(tmp_path)
    app = create_app(settings)
    with app.state.db.session() as session:
        session.add(Track(uri="local:old", title="Previous local decision"))
        session.add(Setting(key="account", value={"name": "Previous account"}))
    backup = app.state.db.backup()
    app.state.db.engine.dispose()
    restarted = create_app(settings)
    with restarted.state.db.session() as session:
        assert session.scalar(select(Track)) is None
        assert session.get(Setting, "account") is None
    assert not backup.exists()


def test_lost_authorization_clears_stale_account_before_returning_data(tmp_path):
    app = create_app(Settings(tmp_path))
    spotify = app.state.service.spotify
    spotify.tokens.write({"refresh_token": "domain-authorization"})
    with app.state.db.session() as session:
        session.add(Track(uri="local:expired", title="Previous local entry"))
        session.add(Setting(key="account", value={"name": "Previous account"}))
    spotify.tokens.clear()
    with TestClient(app) as client:
        stats = client.get("/api/progress").json()
        assert stats["total"] == 0 and stats["account"] == {}
        assert stats["spotify_liked"] == stats["spotify_playlists"] == 0
    with app.state.db.session() as session:
        assert session.scalar(select(Track)) is None
