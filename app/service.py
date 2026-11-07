"""Catalog readiness, enrichment jobs and guarded Spotify publication."""

import json
import threading
from datetime import datetime, timezone

from . import musicbrainz
from .db import DATA_DIR, active_tracks, audit, connect, replace_import, set_setting, setting
from .domain import memberships, parse_json
from .rules import mentions_genre, select_tracks
from .spotify import SpotifyClient, SpotifyError, fetch_snapshot


_worker = None
_worker_lock = threading.Lock()
_import_worker = None
_import_lock = threading.Lock()


def genre_map(db):
    return {row["slug"]: dict(row) for row in db.execute("SELECT * FROM genres ORDER BY name")}


def import_spotify():
    with connect() as db:
        managed = {row["spotify_id"] for row in db.execute("SELECT spotify_id FROM smart_playlists WHERE spotify_id IS NOT NULL")}
    with SpotifyClient() as client:
        records, sources, playlists, skipped = fetch_snapshot(client, managed)
    with connect() as db:
        replace_import(db, records, sources, playlists)
        db.execute("UPDATE smart_playlists SET last_published_at=NULL")
        set_setting(db, "last_import", datetime.now(timezone.utc).isoformat())
        set_setting(db, "skipped_playlists", json.dumps(skipped, ensure_ascii=False))
    return {"tracks": len(records), "occurrences": len(sources), "playlists": len(playlists), "skipped": skipped}


def _import_loop():
    try:
        result = import_spotify()
        with connect() as db:
            set_setting(db, "import_status", json.dumps({"state": "done", **result}, ensure_ascii=False))
    except Exception as exc:
        with connect() as db:
            set_setting(db, "import_status", json.dumps({"state": "error", "message": str(exc)[:300]}, ensure_ascii=False))


def start_import():
    global _import_worker
    with _import_lock:
        if _import_worker and _import_worker.is_alive():
            return False
        with connect() as db:
            set_setting(db, "import_status", json.dumps({"state": "running"}))
        _import_worker = threading.Thread(target=_import_loop, name="spotify-import", daemon=True)
        _import_worker.start()
        return True


def _enrichment_loop():
    while True:
        with connect() as db:
            row = db.execute("""SELECT t.* FROM tracks t WHERE enrichment_state='pending'
                AND EXISTS(SELECT 1 FROM sources s WHERE s.track_uri=t.spotify_uri)
                ORDER BY t.spotify_uri LIMIT 1""").fetchone()
            if not row:
                set_setting(db, "enrichment_worker", "idle")
                return
            track = dict(row)
            db.execute("UPDATE tracks SET enrichment_state='working' WHERE spotify_uri=?", (track["spotify_uri"],))
        try:
            result = musicbrainz.enrich(track)
            with connect() as db:
                db.execute("""UPDATE tracks SET enrichment_state=?, enrichment_error=?, mb_recording_id=?,
                    mb_genres_json=?, mb_release_date=?, language=COALESCE(language,?),
                    region_hint=?, region=COALESCE(region,?), evidence_json=? WHERE spotify_uri=?""",
                    (result["state"], result.get("error"), result.get("recording_id"),
                     json.dumps(result.get("genres", []), ensure_ascii=False), result.get("release_date"),
                     result.get("language"), result.get("region_hint"), result.get("region_hint"),
                     json.dumps(result.get("evidence", {}), ensure_ascii=False), track["spotify_uri"]))
        except Exception as exc:
            with connect() as db:
                db.execute("UPDATE tracks SET enrichment_state='error',enrichment_error=? WHERE spotify_uri=?",
                           (str(exc)[:300], track["spotify_uri"]))
                set_setting(db, "enrichment_worker", "paused")
            return


def start_enrichment():
    global _worker
    with _worker_lock:
        if _worker and _worker.is_alive():
            return False
        with connect() as db:
            db.execute("UPDATE tracks SET enrichment_state='pending' WHERE enrichment_state='working'")
            set_setting(db, "enrichment_worker", "running")
        _worker = threading.Thread(target=_enrichment_loop, name="musicbrainz-enrichment", daemon=True)
        _worker.start()
        return True


def catalog_status(db):
    tracks = [t for t in active_tracks(db) if not t["publish_excluded"]]
    playlists = db.execute("SELECT * FROM smart_playlists ORDER BY id").fetchall()
    genres = genre_map(db)
    pending = [t for t in tracks if t["status"] not in ("confirmed", "auto")
               or not t["primary_genre"] or not t["version_type"] or not t["language"] or not t["region"]]
    covered = {t["spotify_uri"]: set() for t in tracks}
    for playlist in playlists:
        try:
            rule = json.loads(playlist["rule_json"])
            for track in select_tracks(rule, tracks, genres):
                covered[track["spotify_uri"]].update(
                    slug for slug in memberships(track, genres) if mentions_genre(rule, slug))
        except (ValueError, KeyError):
            pass
    uncovered = [t for t in tracks if memberships(t, genres) - covered[t["spotify_uri"]]]
    excluded = db.execute("""SELECT COUNT(*) FROM tracks t WHERE publish_excluded=1 AND
        EXISTS(SELECT 1 FROM sources s WHERE s.track_uri=t.spotify_uri)""").fetchone()[0]
    return {"total": len(tracks), "pending": len(pending), "uncovered": len(uncovered),
            "excluded": excluded, "playlists": len(playlists),
            "ready": bool(tracks and playlists and not pending and not uncovered)}


def preview_playlist(db, playlist):
    tracks = [t for t in active_tracks(db) if not t["publish_excluded"]]
    return select_tracks(json.loads(playlist["rule_json"]), tracks, genre_map(db))


def _require_ready(db):
    status = catalog_status(db)
    if not status["ready"]:
        raise ValueError(f"Catálogo incompleto: {status['pending']} pendentes e {status['uncovered']} sem playlist.")


def publish_private(playlist_id):
    with connect() as db:
        _require_ready(db)
        playlist = db.execute("SELECT * FROM smart_playlists WHERE id=?", (playlist_id,)).fetchone()
        if not playlist:
            raise ValueError("Playlist não encontrada.")
        uris = [t["spotify_uri"] for t in preview_playlist(db, playlist)]
        spotify_id = playlist["spotify_id"]
    with SpotifyClient() as client:
        if not spotify_id:
            created = client.request("POST", "/me/playlists", payload={
                "name": playlist["name"], "description": playlist["description"], "public": False})
            spotify_id = created["id"]
            with connect() as db:
                db.execute("UPDATE smart_playlists SET spotify_id=?,visibility='private' WHERE id=?", (spotify_id, playlist_id))
        else:
            client.request("PUT", f"/playlists/{spotify_id}", payload={
                "name": playlist["name"], "description": playlist["description"], "public": False})
        client.request("PUT", f"/playlists/{spotify_id}/items", payload={"uris": uris[:100]})
        for start in range(100, len(uris), 100):
            client.request("POST", f"/playlists/{spotify_id}/items", payload={"uris": uris[start:start + 100]})
    with connect() as db:
        db.execute("UPDATE smart_playlists SET visibility='private',last_published_at=CURRENT_TIMESTAMP WHERE id=?", (playlist_id,))
        audit(db, "publish_private", {"playlist_id": playlist_id, "spotify_id": spotify_id, "count": len(uris)})
    return len(uris)


def publish_all_public():
    with connect() as db:
        _require_ready(db)
        playlists = db.execute("SELECT * FROM smart_playlists").fetchall()
        if any(not p["spotify_id"] or not p["last_published_at"] for p in playlists):
            raise ValueError("Primeiro gere e confira todas as playlists privadas.")
    with SpotifyClient() as client:
        for playlist in playlists:
            client.request("PUT", f"/playlists/{playlist['spotify_id']}", payload={"public": True})
            with connect() as db:
                db.execute("UPDATE smart_playlists SET visibility='public' WHERE id=?", (playlist["id"],))
                audit(db, "publish_public", {"playlist_id": playlist["id"]})
    return len(playlists)


def liked_trim_plan(client, db):
    _require_ready(db)
    liked = [(item.get("added_at") or "", (item.get("track") or {}).get("uri"))
             for item in client.pages("/me/tracks")]
    liked = [(date, uri) for date, uri in liked if uri]
    liked.sort(key=lambda x: x[0], reverse=True)
    active = {t["spotify_uri"]: t for t in active_tracks(db) if not t["publish_excluded"]}
    if any(uri not in active for _, uri in liked):
        raise ValueError("Há curtidas novas fora do catálogo. Sincronize antes de reduzir.")
    managed = db.execute("SELECT * FROM smart_playlists WHERE spotify_id IS NOT NULL AND last_published_at IS NOT NULL").fetchall()
    if len(managed) != db.execute("SELECT COUNT(*) FROM smart_playlists").fetchone()[0]:
        raise ValueError("Gere todas as playlists privadas antes de reduzir as curtidas.")
    return liked, managed, active


def trim_liked():
    with SpotifyClient() as client:
        with connect() as db:
            liked, managed, active = liked_trim_plan(client, db)
        actual_members = {}
        for playlist in managed:
            actual_members[playlist["id"]] = set()
            for item in client.pages(f"/playlists/{playlist['spotify_id']}/items"):
                uri = (item.get("item") or item.get("track") or {}).get("uri")
                if uri:
                    actual_members[playlist["id"]].add(uri)
        with connect() as db:
            genres = genre_map(db)
        rules = {p["id"]: json.loads(p["rule_json"]) for p in managed}
        missing = []
        for _, uri in liked:
            required = memberships(active[uri], genres)
            covered = {slug for p in managed for slug in required
                       if uri in actual_members[p["id"]] and mentions_genre(rules[p["id"]], slug)}
            if required - covered:
                missing.append(uri)
        if missing:
            raise ValueError(f"{len(missing)} curtidas ainda não constam em todas as playlists de gênero necessárias.")
        excess = [uri for _, uri in liked[50:]]
        if not excess:
            return 0
        backup = DATA_DIR / f"liked-backup-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.json"
        backup.write_text(json.dumps({"created_at": datetime.now(timezone.utc).isoformat(),
                                      "liked": [{"added_at": date, "uri": uri} for date, uri in liked]},
                                     ensure_ascii=False, indent=2), encoding="utf-8")
        for start in range(0, len(excess), 40):
            batch = excess[start:start + 40]
            client.request("DELETE", "/me/library", params={"uris": ",".join(batch)})
            with connect() as db:
                audit(db, "liked_removed", {"backup": backup.name, "uris": batch})
        with connect() as db:
            set_setting(db, "last_liked_backup", backup.name)
    import_spotify()
    return len(excess)
