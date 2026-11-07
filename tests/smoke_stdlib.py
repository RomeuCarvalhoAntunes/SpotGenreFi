"""Core smoke checks that run even when optional web/ML packages are unavailable."""

import json
import unittest
import uuid
from pathlib import Path

from app import db
from app.domain import memberships
from app.rules import select_tracks


class CoreSmoke(unittest.TestCase):
    def setUp(self):
        self.old_dir, self.old_path = db.DATA_DIR, db.DB_PATH
        db.DATA_DIR = Path(__file__).resolve().parent
        db.DB_PATH = db.DATA_DIR / f".smoke-{uuid.uuid4().hex}.sqlite3"
        self.test_path = db.DB_PATH
        db.init_db()

    def tearDown(self):
        db.DATA_DIR, db.DB_PATH = self.old_dir, self.old_path
        for suffix in ("", "-wal", "-shm"):
            Path(str(self.test_path) + suffix).unlink(missing_ok=True)

    def test_import_retains_decision_and_sources(self):
        uri = "spotify:track:one"
        record = {"spotify_uri": uri, "name": "Canção", "artist": "Artista", "album": "Álbum",
                  "isrc": None, "album_release_date": "2024-06-01", "release_precision": "day",
                  "version_type": "original", "publish_excluded": 0}
        source = {"track_uri": uri, "kind": "liked", "source_id": "", "source_name": "Curtidas",
                  "added_at": "2024-07-01T00:00:00Z", "ordinal": 0}
        managed = {**source, "kind": "managed", "source_id": "playlist1", "source_name": "Gerada"}
        with db.connect() as conn:
            db.replace_import(conn, {uri: record}, [source, managed], [])
            conn.execute("UPDATE tracks SET primary_genre='funk',status='confirmed' WHERE spotify_uri=?", (uri,))
        with db.connect() as conn:
            db.replace_import(conn, {uri: record}, [managed], [])
            song = db.active_tracks(conn)[0]
            self.assertEqual(song["primary_genre"], "funk")
            self.assertIsNone(song["liked_at"])
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0], 1)

    def test_hybrid_and_sort(self):
        genres = {"funknejo": {"kind": "subgenre", "dominant_parent": "sertanejo"},
                  "sertanejo": {"kind": "primary"}, "funk": {"kind": "primary"}}
        def item(uri, date):
            return {"spotify_uri": uri, "primary_genre": "sertanejo", "secondary_genres_json": "[]",
                    "subgenres_json": json.dumps(["funknejo"]), "release_date_override": None,
                    "mb_release_date": date, "album_release_date": None, "region": "brasileira",
                    "language": "pt", "version_type": "original", "liked_at": None, "artist": "A"}
        older, newer = item("spotify:track:a", "2020"), item("spotify:track:b", "2025")
        self.assertEqual(memberships(older, genres), {"sertanejo", "funknejo"})
        result = select_tracks({"field": "genre", "operator": "eq", "value": "funknejo"}, [older, newer], genres)
        self.assertEqual([r["spotify_uri"] for r in result], ["spotify:track:b", "spotify:track:a"])


if __name__ == "__main__":
    unittest.main()
