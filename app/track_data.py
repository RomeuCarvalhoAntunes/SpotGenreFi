"""Metadados por gravação: preserve valores conhecidos e decisões editoriais."""

import hashlib
import json
import re

from sqlalchemy import select

from app.models import Evidence
from app.spotify import spotify_image
from app.taxonomy import normalize


def recording_key(track):
    values = {
        "uri": track.uri,
        "title": re.sub(r"[^a-z0-9]+", " ", normalize(track.title)).strip(),
        "artists": sorted(
            re.sub(r"[^a-z0-9]+", " ", normalize(artist.get("name", ""))).strip()
            for artist in track.artists
        ),
        "isrc": (getattr(track, "isrc", "") or "").upper(),
        "duration_ms": getattr(track, "duration_ms", 0) or 0,
    }
    return hashlib.sha256(
        json.dumps(values, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


def metadata(item):
    if not isinstance(item, dict):
        return {}
    album = item.get("album") if isinstance(item.get("album"), dict) else {}
    external = (
        item.get("external_ids") if isinstance(item.get("external_ids"), dict) else {}
    )
    values = {}
    for key, value in {
        "title": item.get("name"),
        "album": album.get("name"),
        "album_id": album.get("id"),
        "album_date": album.get("release_date"),
        "isrc": external.get("isrc"),
    }.items():
        if isinstance(value, str) and value.strip():
            values[key] = value.strip()
    artists = item.get("artists")
    if isinstance(artists, list):
        artists = [
            {
                "name": artist["name"].strip(),
                **({"id": artist["id"]} if isinstance(artist.get("id"), str) else {}),
            }
            for artist in artists
            if isinstance(artist, dict)
            and isinstance(artist.get("name"), str)
            and artist["name"].strip()
        ]
        if artists:
            values["artists"] = artists
    duration = item.get("duration_ms")
    if (
        isinstance(duration, (int, float))
        and not isinstance(duration, bool)
        and duration > 0
    ):
        values["duration_ms"] = int(duration)
    if isinstance(item.get("is_playable"), bool):
        values["playable"] = item["is_playable"]
    if isinstance(item.get("is_local"), bool):
        values["local"] = item["is_local"]
    image = spotify_image(album.get("images"))
    if image:
        values["image"] = image
    return values


def apply_metadata(track, item):
    values = metadata(item)
    for key, value in values.items():
        if key != "image":
            setattr(track, key, value)
    if track.uri.startswith("spotify:local:"):
        track.local = True
    return values.get("image", "")


def missing_metadata(item):
    values = metadata(item)
    return any(
        not values.get(key)
        for key in (
            "title",
            "artists",
            "album",
            "album_date",
            "duration_ms",
            "isrc",
            "image",
        )
    )


def save_album(session, track, image=""):
    item = session.scalar(
        select(Evidence).where(
            Evidence.track_uri == track.uri, Evidence.provider == "spotify-album"
        )
    )
    if item is None:
        item = Evidence(track_uri=track.uri, provider="spotify-album", payload={})
        session.add(item)
    item.url = (
        f"https://open.spotify.com/album/{track.album_id}"
        if track.album_id
        else item.url or ""
    )
    previous = item.payload or {}
    if previous.get("album") and previous["album"] != track.album:
        previous = {key: value for key, value in previous.items() if key != "image"}
    item.payload = {
        **previous,
        "matched": True,
        "album": track.album,
        "soundtrack": bool(
            re.search(
                r"soundtrack|trilha sonora|original score|banda sonora",
                track.album or "",
                re.I,
            )
        ),
        **({"image": image} if image else {}),
    }
    return item


def album_images(session, uris):
    return {
        item.track_uri: item.payload.get("image", "")
        for item in session.scalars(
            select(Evidence).where(
                Evidence.provider == "spotify-album", Evidence.track_uri.in_(uris)
            )
        )
    }
