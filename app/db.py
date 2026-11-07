"""Small SQLite boundary. Spotify identifiers are keys; user decisions survive reimports."""

import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path


DATA_DIR = Path(os.getenv("DATA_DIR", "data"))
DB_PATH = DATA_DIR / "music.sqlite3"


@contextmanager
def connect():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DB_PATH, timeout=30)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA journal_mode=WAL")
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def init_db():
    with connect() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY, value TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS tracks (
            spotify_uri TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            artist TEXT NOT NULL DEFAULT '',
            album TEXT NOT NULL DEFAULT '',
            isrc TEXT,
            album_release_date TEXT,
            release_precision TEXT,
            release_date_override TEXT,
            mb_release_date TEXT,
            version_type TEXT,
            publish_excluded INTEGER NOT NULL DEFAULT 0,
            language TEXT,
            region TEXT,
            region_hint TEXT,
            mb_recording_id TEXT,
            mb_genres_json TEXT NOT NULL DEFAULT '[]',
            enrichment_state TEXT NOT NULL DEFAULT 'pending',
            enrichment_error TEXT,
            primary_genre TEXT,
            secondary_genres_json TEXT NOT NULL DEFAULT '[]',
            subgenres_json TEXT NOT NULL DEFAULT '[]',
            status TEXT NOT NULL DEFAULT 'pending',
            model_confidence REAL,
            suggested_primary TEXT,
            suggested_secondaries_json TEXT NOT NULL DEFAULT '[]',
            suggested_subgenres_json TEXT NOT NULL DEFAULT '[]',
            evidence_json TEXT NOT NULL DEFAULT '{}',
            liked_at TEXT,
            last_seen_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS sources (
            track_uri TEXT NOT NULL REFERENCES tracks(spotify_uri),
            kind TEXT NOT NULL,
            source_id TEXT NOT NULL DEFAULT '',
            source_name TEXT NOT NULL DEFAULT '',
            added_at TEXT,
            ordinal INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY(track_uri, kind, source_id, ordinal)
        );
        CREATE INDEX IF NOT EXISTS idx_sources_track ON sources(track_uri);
        CREATE TABLE IF NOT EXISTS genres (
            slug TEXT PRIMARY KEY,
            name TEXT NOT NULL UNIQUE,
            kind TEXT NOT NULL CHECK(kind IN ('primary','subgenre')),
            parent_a TEXT,
            parent_b TEXT,
            dominant_parent TEXT,
            synonyms_json TEXT NOT NULL DEFAULT '[]'
        );
        CREATE TABLE IF NOT EXISTS smart_playlists (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            rule_json TEXT NOT NULL,
            spotify_id TEXT,
            visibility TEXT NOT NULL DEFAULT 'draft',
            last_published_at TEXT
        );
        CREATE TABLE IF NOT EXISTS audit_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            kind TEXT NOT NULL,
            detail_json TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        """)


def setting(db, key, default=None):
    row = db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(db, key, value):
    db.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))


def audit(db, kind, detail):
    db.execute("INSERT INTO audit_events(kind, detail_json) VALUES(?,?)", (kind, json.dumps(detail, ensure_ascii=False)))


def active_tracks(db, where="", params=()):
    sql = "SELECT t.* FROM tracks t WHERE EXISTS (SELECT 1 FROM sources s WHERE s.track_uri=t.spotify_uri)"
    if where:
        sql += " AND " + where
    return db.execute(sql + " ORDER BY t.name COLLATE NOCASE", params).fetchall()


def replace_import(db, records, sources, imported_playlist_ids):
    """Apply one complete Spotify snapshot atomically; interrupted fetches do nothing."""
    for item in records.values():
        db.execute("""
        INSERT INTO tracks(spotify_uri,name,artist,album,isrc,album_release_date,release_precision,version_type,publish_excluded,last_seen_at)
        VALUES(:spotify_uri,:name,:artist,:album,:isrc,:album_release_date,:release_precision,:version_type,:publish_excluded,CURRENT_TIMESTAMP)
        ON CONFLICT(spotify_uri) DO UPDATE SET
            name=excluded.name, artist=excluded.artist, album=excluded.album,
            isrc=excluded.isrc, album_release_date=excluded.album_release_date,
            release_precision=excluded.release_precision, last_seen_at=CURRENT_TIMESTAMP
        """, item)
    db.execute("DELETE FROM sources WHERE kind='liked'")
    db.execute("DELETE FROM sources WHERE kind IN ('playlist','managed')")
    db.execute("UPDATE tracks SET liked_at=NULL")
    for source in sources:
        db.execute("""
        INSERT OR REPLACE INTO sources(track_uri,kind,source_id,source_name,added_at,ordinal)
        VALUES(:track_uri,:kind,:source_id,:source_name,:added_at,:ordinal)
        """, source)
        if source["kind"] == "liked":
            db.execute("UPDATE tracks SET liked_at=? WHERE spotify_uri=?", (source["added_at"], source["track_uri"]))
    audit(db, "import", {"tracks": len(records), "occurrences": len(sources), "playlists": len(imported_playlist_ids)})
