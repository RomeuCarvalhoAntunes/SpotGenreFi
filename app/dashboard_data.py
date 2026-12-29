"""Seleções somente de leitura compartilhadas entre os anéis e seus detalhes."""

from collections import defaultdict

from sqlalchemy import func, select

from app.models import Evidence, LanguageDecision
from app.track_data import recording_key


def is_spotify_track(track):
    return not track.local and not track.uri.startswith("spotify:local:")


def has_date(track):
    return bool(track.manual_date or track.recording_date or track.album_date)


def personal_language_ids(session, tracks):
    known = {
        t.uri: t
        for t in tracks
        if is_spotify_track(t) and t.language not in {"und", "mul"}
    }
    if not known:
        return set()
    return {
        uri
        for uri, identity in session.execute(
            select(LanguageDecision.track_uri, LanguageDecision.identity).where(
                LanguageDecision.state == "personal",
                LanguageDecision.track_uri.in_(list(known)),
            )
        )
        if uri in known and identity == recording_key(known[uri])
    }


def direct_lastfm_ids(session, tracks):
    spotify = {t.uri: t for t in tracks if is_spotify_track(t)}
    if not spotify:
        return set()
    query = select(Evidence.track_uri, Evidence.payload["_identity"].as_string()).where(
        Evidence.track_uri.in_(list(spotify)),
        Evidence.provider == "lastfm",
        Evidence.error == "",
        Evidence.payload["matched"].as_boolean().is_(True),
        Evidence.payload["scope"].as_string() == "recording",
        func.json_array_length(Evidence.payload["tags"]) > 0,
    )
    return {
        uri
        for uri, identity in session.execute(query)
        if uri in spotify and (not identity or identity == recording_key(spotify[uri]))
    }


def origins_by_track(origins):
    grouped = defaultdict(dict)
    for origin in origins:
        grouped[origin.track_uri][origin.source_id] = {
            "id": origin.source_id,
            "name": origin.source_name or "Nome não disponível",
        }
    return {
        uri: sorted(
            items.values(), key=lambda i: (i["id"] != "liked", i["name"].casefold())
        )
        for uri, items in grouped.items()
    }


def library_preview(available, liked_total):
    """As maiores playlists e as curtidas, ordenadas pela quantidade de músicas."""
    ordered = sorted(
        available or [],
        key=lambda item: (
            -(item.get("total") if isinstance(item.get("total"), int) else -1),
            item["name"].casefold(),
        ),
    )
    cards = [
        {
            "id": i["id"],
            "name": i["name"],
            "image": i.get("image", ""),
            "total": i.get("total"),
        }
        for i in ordered[:3]
    ] + [
        {
            "id": "liked",
            "name": "Músicas curtidas",
            "image": "/static/brand/liked-songs.svg",
            "total": liked_total,
        }
    ]
    return sorted(
        cards,
        key=lambda item: (
            -(item["total"] if isinstance(item.get("total"), int) else -1),
            item["name"].casefold(),
        ),
    )
