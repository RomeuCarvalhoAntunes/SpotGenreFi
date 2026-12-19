"""Validação de metadados públicos; estilos de lançamento permanecem contextuais."""

import re
from uuid import UUID

from app.enrichment import same_recording, words
from app.evidence import SourceError


def valid_mbid(value):
    try:
        return isinstance(value, str) and str(UUID(value)) == value.lower()
    except (ValueError, AttributeError):
        return False


def musicbrainz_payload(recording):
    identity = recording.get("id")
    if not valid_mbid(identity):
        raise SourceError(
            "invalid_response", "Identificador de gravação MusicBrainz incompatível."
        )
    tags = set()
    for field in ("tags", "genres"):
        entries = recording.get(field, [])
        if not isinstance(entries, list):
            raise SourceError(
                "invalid_response", "MusicBrainz devolveu tags incompatíveis."
            )
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            name, count = entry.get("name"), entry.get("count")
            if (
                isinstance(name, str)
                and name.strip()
                and type(count) in (int, float)
                and count > 0
            ):
                tags.add(name.strip())
    payload = {
        "matched": True,
        "scope": "recording",
        "source_family": "musicbrainz",
        "tags": sorted(tags),
        "recording_id": identity.lower(),
        "recording_date": recording.get("first-release-date", ""),
    }
    if "relations" in recording:
        from app.language_metadata import work_language_payload

        payload.update(work_language_payload(recording))
    return payload


def listenbrainz_payload(recording_id, data):
    """A chave MBID é a identidade verificada; tags de artista/álbum são ignoradas."""
    item = data.get(recording_id)
    if item is None:
        return {"matched": False, "reason": "Gravação ausente no ListenBrainz."}
    if not isinstance(item, dict) or not isinstance(item.get("tag"), dict):
        raise SourceError(
            "invalid_response", "ListenBrainz devolveu metadados incompatíveis."
        )
    tags = item["tag"].get("recording", [])
    if not isinstance(tags, list):
        raise SourceError(
            "invalid_response", "ListenBrainz devolveu tags incompatíveis."
        )
    return {
        "matched": True,
        "scope": "recording",
        "source_family": "musicbrainz",
        "recording_id": recording_id,
        "tags": sorted(
            {
                tag["tag"]
                for tag in tags
                if isinstance(tag, dict)
                and isinstance(tag.get("tag"), str)
                and isinstance(tag.get("count"), (int, float))
                and tag["count"] > 0
            }
        ),
        "reason": "Tags da gravação provenientes do MusicBrainz; não são uma confirmação independente.",
    }


def discogs_artists(artists):
    if not isinstance(artists, list):
        return []
    return [
        re.sub(r"\s+\(\d+\)$", "", artist["name"])
        for artist in artists
        if isinstance(artist, dict) and isinstance(artist.get("name"), str)
    ]


def discogs_duration(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d+:\d{2}(?::\d{2})?", value):
        return None
    total = 0
    for part in value.split(":"):
        total = total * 60 + int(part)
    return total * 1000 or None


def discogs_tracks(rows):
    for row in rows:
        if not isinstance(row, dict):
            continue
        if row.get("type_") != "heading":
            yield row
        yield from discogs_tracks(row.get("sub_tracks", []))


def discogs_matches(track, release):
    if not track.album or words(release.get("title", "")) != words(track.album):
        return False
    artists = discogs_artists(release.get("artists", []))
    return any(
        same_recording(
            track,
            item.get("title", ""),
            discogs_artists(item.get("artists", [])) or artists,
            discogs_duration(item.get("duration")),
        )
        for item in discogs_tracks(release.get("tracklist", []))
    )


def discogs_payload(track, releases):
    candidates = [release for release in releases if discogs_matches(track, release)]
    # Várias edições com estilos divergentes exigem abstenção.
    signatures = {
        tuple(sorted(set(release.get("genres", []) + release.get("styles", []))))
        for release in candidates
    }
    if not candidates or len(signatures) != 1:
        return {
            "matched": False,
            "reason": "Lançamento/faixa sem correspondência segura ou com estilos divergentes.",
        }, "https://www.discogs.com"
    release = candidates[0]
    return {
        "matched": True,
        "scope": "release",
        "source_family": "discogs",
        "album_tags": list(next(iter(signatures))),
        "release_id": release["id"],
        "release_title": release["title"],
        "source_fetched_at": min(r.get("_fetched_at", "") for r in candidates),
        "reason": "Estilos do lançamento que contém a faixa; usados apenas como contexto para revisão.",
    }, f"https://www.discogs.com/release/{release['id']}"
