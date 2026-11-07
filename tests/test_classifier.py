from app import db
from app.classifier import run_classifier


def test_local_model_suggests_without_changing_confirmed(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DATA_DIR", tmp_path)
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "model.sqlite3")
    db.init_db()
    with db.connect() as conn:
        conn.execute("INSERT INTO genres(slug,name,kind) VALUES('funk','Funk','primary')")
        conn.execute("INSERT INTO genres(slug,name,kind) VALUES('pop','Pop','primary')")
        records = {}
        sources = []
        for i in range(13):
            uri = f"spotify:track:{i}"
            records[uri] = {"spotify_uri": uri, "name": f"{'Batida funk' if i < 6 or i == 12 else 'Canção pop'} {i}",
                            "artist": "DJ Fictício" if i < 6 or i == 12 else "Banda Fictícia",
                            "album": "Álbum", "isrc": None, "album_release_date": "2024",
                            "release_precision": "year", "version_type": "original", "publish_excluded": 0}
            sources.append({"track_uri": uri, "kind": "playlist", "source_id": "source",
                            "source_name": "Biblioteca", "added_at": "2024-01-01", "ordinal": i})
        db.replace_import(conn, records, sources, ["source"])
        for i in range(12):
            conn.execute("UPDATE tracks SET primary_genre=?,status='confirmed' WHERE spotify_uri=?",
                         ("funk" if i < 6 else "pop", f"spotify:track:{i}"))
        result = run_classifier(conn)
        assert result["suggested"] == 1
        pending = conn.execute("SELECT * FROM tracks WHERE spotify_uri='spotify:track:12'").fetchone()
        assert pending["suggested_primary"] == "funk"
        assert pending["status"] == "pending"
        confirmed = conn.execute("SELECT * FROM tracks WHERE spotify_uri='spotify:track:0'").fetchone()
        assert confirmed["status"] == "confirmed" and confirmed["primary_genre"] == "funk"
