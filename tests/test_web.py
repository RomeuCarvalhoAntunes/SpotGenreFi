import json

from fastapi.testclient import TestClient

from app import db, demo, main


def test_pages_and_taxonomy_forms(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DATA_DIR", tmp_path)
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "web.sqlite3")
    monkeypatch.setenv("DEMO_MODE", "1")
    db.init_db()
    client = TestClient(main.app)
    try:
        for path in ("/", "/genres", "/tracks", "/smart", "/health"):
            response = client.get(path)
            assert response.status_code == 200, (path, response.text[:300])
        response = client.post("/genres", data={"name": "Funk", "kind": "primary"}, follow_redirects=True)
        assert response.status_code == 200
        response = client.post("/genres", data={"name": "Sertanejo", "kind": "primary"}, follow_redirects=True)
        assert response.status_code == 200
        response = client.post("/genres", data={"name": "Funknejo", "kind": "subgenre",
                                                "parent_a": "funk", "parent_b": "sertanejo",
                                                "dominant_parent": "sertanejo"}, follow_redirects=True)
        assert "Funknejo" in response.text
        uri = "spotify:track:demo-one"
        with db.connect() as conn:
            db.replace_import(conn, {uri: {"spotify_uri": uri, "name": "Faixa de teste", "artist": "Artista",
                                           "album": "Álbum", "isrc": None, "album_release_date": "2025",
                                           "release_precision": "year", "version_type": "original", "publish_excluded": 0}},
                              [{"track_uri": uri, "kind": "liked", "source_id": "", "source_name": "Curtidas",
                                "added_at": "2025-01-01", "ordinal": 0}], [])
        response = client.get("/track", params={"uri": uri})
        assert response.status_code == 200 and "Faixa de teste" in response.text
        response = client.post("/track/save", data={"uri": uri, "primary_genre": "sertanejo",
                                                  "subgenres": "funknejo", "language": "pt",
                                                  "region": "brasileira", "version_type": "original"}, follow_redirects=True)
        assert response.status_code == 200 and "Classificação salva" in response.text
        rule = {"op": "and", "children": [{"field": "genre", "operator": "eq", "value": "sertanejo"}]}
        response = client.post("/smart", data={"name": "Sertanejo", "rule_json": json.dumps(rule)}, follow_redirects=True)
        assert response.status_code == 200
        assert client.get("/smart/1").status_code == 200
        blocked = client.post("/smart/1/private", follow_redirects=True)
        assert "não altera Spotify" in blocked.text
    finally:
        client.close()


def test_demo_catalog_renders_without_spotify(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DATA_DIR", tmp_path)
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "demo.sqlite3")
    monkeypatch.setenv("DEMO_MODE", "1")
    demo.seed()
    client = TestClient(main.app)
    try:
        dashboard = client.get("/")
        assert dashboard.status_code == 200
        assert "12" in dashboard.text and "Demonstração com faixas fictícias" in dashboard.text
        preview = client.get("/smart/4")
        assert preview.status_code == 200 and "Poeira e Neon" in preview.text
    finally:
        client.close()
