import json

import pytest

from app import db, service, spotify


@pytest.fixture
def local_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DATA_DIR", tmp_path)
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.sqlite3")
    monkeypatch.setattr(service, "DATA_DIR", tmp_path)
    db.init_db()
    return tmp_path


def record(uri, title="Song", date="2024-01-01"):
    return {"spotify_uri": uri, "name": title, "artist": "Artist", "album": "Album",
            "isrc": None, "album_release_date": date, "release_precision": "day",
            "version_type": "original", "publish_excluded": 0}


def source(uri, kind="liked", source_id="", ordinal=0, added_at="2024-01-01T00:00:00Z"):
    return {"track_uri": uri, "kind": kind, "source_id": source_id,
            "source_name": "Liked" if kind == "liked" else "Playlist", "added_at": added_at,
            "ordinal": ordinal}


def test_snapshot_preserves_labels_and_occurrences(local_db):
    uri = "spotify:track:abc"
    with db.connect() as conn:
        db.replace_import(conn, {uri: record(uri)}, [source(uri), source(uri, "playlist", "p1", 0),
                                                    source(uri, "playlist", "p1", 1)], ["p1"])
        conn.execute("UPDATE tracks SET primary_genre='funk',status='confirmed' WHERE spotify_uri=?", (uri,))
    with db.connect() as conn:
        db.replace_import(conn, {uri: record(uri, title="Song updated")}, [source(uri, "playlist", "p1", 0)], ["p1"])
        row = conn.execute("SELECT * FROM tracks WHERE spotify_uri=?", (uri,)).fetchone()
        assert row["primary_genre"] == "funk" and row["name"] == "Song updated"
        assert row["liked_at"] is None
        assert conn.execute("SELECT COUNT(*) FROM sources WHERE track_uri=?", (uri,)).fetchone()[0] == 1


def test_managed_playlist_keeps_removed_like_in_catalog(local_db):
    uri = "spotify:track:abc"
    with db.connect() as conn:
        db.replace_import(conn, {uri: record(uri)}, [source(uri, "liked"), source(uri, "managed", "generated")], [])
        db.replace_import(conn, {uri: record(uri)}, [source(uri, "managed", "generated")], [])
        assert len(db.active_tracks(conn)) == 1
        assert conn.execute("SELECT liked_at FROM tracks WHERE spotify_uri=?", (uri,)).fetchone()[0] is None


def seed_ready_catalog(count):
    with db.connect() as conn:
        conn.execute("INSERT INTO genres(slug,name,kind) VALUES('funk','Funk','primary')")
        records = {f"spotify:track:{i}": record(f"spotify:track:{i}", date=f"2024-{i % 12 + 1:02d}-01") for i in range(count)}
        sources = [source(uri, ordinal=i, added_at=f"2024-01-{i % 28 + 1:02d}T00:00:00Z") for i, uri in enumerate(records)]
        db.replace_import(conn, records, sources, [])
        conn.execute("UPDATE tracks SET primary_genre='funk',language='pt',region='brasileira',status='confirmed'")
        conn.execute("INSERT INTO smart_playlists(name,rule_json,spotify_id,visibility,last_published_at) VALUES(?,?,?,?,CURRENT_TIMESTAMP)",
                     ("Funk", json.dumps({"field": "genre", "operator": "eq", "value": "funk"}), "generated", "private"))


def test_private_publication_uses_newest_first(local_db, monkeypatch):
    seed_ready_catalog(2)
    calls = []

    class FakeSpotify:
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def request(self, method, path, **kwargs):
            calls.append((method, path, kwargs))
            return {}

    monkeypatch.setattr(service, "SpotifyClient", FakeSpotify)
    assert service.publish_private(1) == 2
    replace = next(c for c in calls if c[0] == "PUT" and c[1].endswith("/items"))
    assert replace[2]["payload"]["uris"] == ["spotify:track:1", "spotify:track:0"]


def test_liked_trim_keeps_50_and_writes_backup(local_db, monkeypatch):
    seed_ready_catalog(51)
    deleted = []
    imported = []

    class FakeSpotify:
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def pages(self, path, limit=50):
            if path == "/me/tracks":
                for i in range(51):
                    yield {"added_at": f"2024-01-{i + 1:02d}T00:00:00Z", "track": {"uri": f"spotify:track:{i}"}}
            else:
                for i in range(51):
                    yield {"item": {"uri": f"spotify:track:{i}"}}
        def request(self, method, path, **kwargs):
            if method == "DELETE": deleted.append(kwargs["params"]["uris"])
            return {}

    monkeypatch.setattr(service, "SpotifyClient", FakeSpotify)
    monkeypatch.setattr(service, "import_spotify", lambda: imported.append(True))
    assert service.trim_liked() == 1
    assert deleted == ["spotify:track:0"]
    assert imported == [True]
    backups = list(local_db.glob("liked-backup-*.json"))
    assert len(backups) == 1
    assert len(json.loads(backups[0].read_text(encoding="utf-8"))["liked"]) == 51


def test_generated_playlists_are_imported_as_managed():
    class FakeClient:
        def request(self, method, path): return {"id": "me"}
        def pages(self, path, limit=50):
            if path == "/me/tracks": return iter([])
            if path == "/me/playlists":
                return iter([{"id": "generated", "name": "Funk", "owner": {"id": "me"}}])
            return iter([{"item": {"uri": "spotify:track:1", "name": "Song", "artists": [], "album": {}}, "added_at": "2024"}])
    records, sources, _, _ = spotify.fetch_snapshot(FakeClient(), {"generated"})
    assert "spotify:track:1" in records
    assert sources[0]["kind"] == "managed"


def test_every_assigned_genre_needs_playlist_coverage(local_db):
    uri = "spotify:track:hybrid"
    with db.connect() as conn:
        conn.execute("INSERT INTO genres(slug,name,kind) VALUES('sertanejo','Sertanejo','primary')")
        conn.execute("INSERT INTO genres(slug,name,kind,parent_a,parent_b,dominant_parent) VALUES('funknejo','Funknejo','subgenre','funk','sertanejo','sertanejo')")
        db.replace_import(conn, {uri: record(uri)}, [source(uri)], [])
        conn.execute("""UPDATE tracks SET primary_genre='sertanejo',subgenres_json='["funknejo"]',
                     language='pt',region='brasileira',status='confirmed' WHERE spotify_uri=?""", (uri,))
        conn.execute("INSERT INTO smart_playlists(name,rule_json) VALUES(?,?)",
                     ("Sertanejo", json.dumps({"field": "genre", "operator": "eq", "value": "sertanejo"})))
        assert service.catalog_status(conn)["uncovered"] == 1
        conn.execute("INSERT INTO smart_playlists(name,rule_json) VALUES(?,?)",
                     ("Funknejo", json.dumps({"field": "genre", "operator": "eq", "value": "funknejo"})))
        assert service.catalog_status(conn)["ready"]
