from fastapi.testclient import TestClient
from sqlalchemy import select

from app.config import Settings
from app.db import Database
from app.domain import validate_profile
from app.main import create_app
from app.models import Genre, Track
from app.setup import valid_callback


def test_real_application_starts_empty_and_exposes_connection(tmp_path):
    settings = Settings(
        tmp_path / "catalog", redirect_uri="http://127.0.0.1:5173/api/auth/callback"
    )
    app = create_app(settings)
    with TestClient(app) as client:
        for path in (
            "/",
            "/settings",
            "/tracks",
            "/genres",
            "/tag-mappings",
            "/enrichment",
            "/playlists",
            "/cleanup",
            "/library",
            "/analysis",
            "/insights",
        ):
            response = client.get(path)
            assert response.status_code == 200
            assert "GenreFi" in response.text
            assert "SpotGenreFi" not in response.text
            assert 'href="/auth/start"' in response.text
            assert "Conectar Spotify" in response.text
        stats = client.get("/api/progress").json()
        assert stats["total"] == 0
        assert stats["accepted"] == 0
        assert stats["playlists"] == []
        assert stats["insights"]["recent"] == []
        assert stats["insights"]["review_agreement"] is None
        assert stats["insights"]["profile_count"] == 37
        assert client.get("/api/auth/callback").status_code == 400
        assert client.post("/settings/sources", data={"liked": "1"}).status_code == 403
    with app.state.db.session() as session:
        assert session.scalar(select(Track)) is None


def test_persisted_genres_match_approved_hierarchy_and_remain_editable(tmp_path):
    database = Database(tmp_path / "catalog")
    try:
        with database.session() as session:
            genres = {genre.id: genre for genre in session.scalars(select(Genre))}
            assert len(genres) == 37
            assert sum(not genre.parents for genre in genres.values()) == 22
            assert genres["funkrap"].dominant == "funk-br"
            assert set(genres["funkrap"].parents) == {"funk-br", "rap-br"}
            assert genres["rock-br"].dominant == "mpb"
            for genre in genres.values():
                validate_profile(genre, genres)
        saved = database.backup()
        database.restore(saved.name)
        with database.session() as session:
            assert len(list(session.scalars(select(Genre)))) == 37
            assert session.scalar(select(Track)) is None
    finally:
        database.engine.dispose()


def test_callback_uses_the_existing_spotify_registration():
    assert valid_callback("http://127.0.0.1:5173/api/auth/callback")
    assert not valid_callback("http://127.0.0.1:5173/settings")
    assert not valid_callback("http://127.0.0.1:5173/tag-mappings")
    assert not valid_callback("http://127.0.0.1:5173/enrichment")
    assert not valid_callback("http://127.0.0.1:5173/auth/start")
    assert not valid_callback("http://127.0.0.1:5173/callback/{path}")
    assert not valid_callback("https://example.com/callback")


def test_initial_theme_is_authorized_before_stylesheets(tmp_path):
    import re

    app = create_app(Settings(tmp_path / "catalog"))
    nonces = []
    with TestClient(app) as client:
        for path in ("/calibration", "/tracks"):
            response = client.get(path)
            assert response.status_code == 200
            script = re.search(
                r'<script nonce="([^"]+)">([\s\S]+?)</script>', response.text
            )
            assert script is not None
            nonce = script[1]
            assert script.end() < response.text.index('rel="stylesheet"')
            assert "document.documentElement.dataset.theme" in script[2]
            assert "spotgenrefi-theme" in script[2]
            assert f'<style nonce="{nonce}">' in response.text
            policy = response.headers["content-security-policy"]
            assert f"script-src 'self' 'nonce-{nonce}'" in policy
            assert f"style-src 'self' 'nonce-{nonce}'" in policy
            assert "unsafe-inline" not in policy and "unsafe-eval" not in policy
            nonces.append(nonce)
    assert nonces[0] != nonces[1]
