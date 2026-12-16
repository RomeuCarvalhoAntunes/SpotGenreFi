"""Aplicação transacional de origens lidas por completo."""

from collections import Counter, defaultdict

from sqlalchemy import delete, select

from app.db import bump, get_setting, set_setting
from app.models import Evidence, Origin, Track, utcnow
from app.evidence import PROVIDERS
from app.track_data import apply_metadata, save_album, recording_key


def commit_snapshot(db, snapshot, source_ids, liked_imported=False):
    if not source_ids:
        raise ValueError(
            "Nenhuma origem pôde ser lida. Os dados anteriores foram preservados."
        )
    db.backup()
    with db.session() as session:
        session.execute(delete(Origin).where(Origin.source_id.in_(source_ids)))
        if liked_imported:
            for track in session.scalars(
                select(Track).where(Track.liked_at.is_not(None))
            ):
                track.liked_at = None
        seen = set()
        occurrences = Counter()
        unique = defaultdict(set)
        for source_id, source_name, entry in snapshot:
            item = entry.get("item") or entry.get("track") or {}
            if not isinstance(item, dict):
                continue
            uri = item.get("uri") or ""
            if not uri.startswith(("spotify:track:", "spotify:local:")):
                continue
            occurrences[source_id] += 1
            unique[source_id].add(uri)
            track = session.get(Track, uri)
            if track is None:
                track = Track(uri=uri, title=item.get("name") or "Faixa sem título")
                session.add(track)
            before = recording_key(track) if track.artists is not None else None
            image = apply_metadata(track, item)
            details = entry.get("_details")
            if isinstance(details, dict) and details.get("uri") == uri:
                image = apply_metadata(track, details) or image
            if before is not None and before != recording_key(track):
                for evidence in session.scalars(
                    select(Evidence).where(
                        Evidence.track_uri == uri, Evidence.provider.in_(PROVIDERS)
                    )
                ):
                    if evidence.payload.get("matched") and not evidence.payload.get(
                        "_identity"
                    ):
                        evidence.payload = {**evidence.payload, "_identity": before}
                if track.status == "automatic":
                    track.classification_revision = 0
            if source_id == "liked":
                track.liked_at = entry.get("added_at")
            session.flush()
            if (uri, source_id) not in seen:
                session.add(
                    Origin(track_uri=uri, source_id=source_id, source_name=source_name)
                )
                seen.add((uri, source_id))
            save_album(session, track, image).fetched_at = utcnow()
        summaries = dict(get_setting(session, "origin_stats", {}))
        for source in source_ids:
            summaries[source] = {
                "occurrences": occurrences[source],
                "unique": len(unique[source]),
                "duplicates": occurrences[source] - len(unique[source]),
            }
        set_setting(session, "origin_stats", summaries)
        bump(session)
        set_setting(
            session,
            "last_import",
            {"at": utcnow(), "tracks": len({uri for uri, source in seen})},
        )
