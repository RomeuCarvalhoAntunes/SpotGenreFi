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
    """Curtidas fixadas no início, seguidas pelas cinco maiores playlists."""
    ordered = sorted(
        available or [],
        key=lambda item: (
            -(item.get("total") if isinstance(item.get("total"), int) else -1),
            item["name"].casefold(),
        ),
    )
    return [
        {
            "id": "liked",
            "name": "Músicas curtidas",
            "image": "/static/brand/liked-songs.svg",
            "total": liked_total,
        }
    ] + [
        {
            "id": i["id"],
            "name": i["name"],
            "image": i.get("image", ""),
            "total": i.get("total"),
        }
        for i in ordered[:5]
    ]


DASHBOARD_SERVICES = {
    "lastfm": ("Last.fm · scraping", ("lastfm",)),
    "musicbrainz": ("MusicBrainz", ("musicbrainz",)),
    "listenbrainz": ("ListenBrainz", ("listenbrainz",)),
    "discogs": ("Discogs", ("discogs",)),
    "lrclib": ("LRCLIB", ("lrclib",)),
    "genius": ("Genius · API e scraping", ("genius_language", "genius_web")),
    "wikidata": ("Wikidata", ("wikidata", "wikidata_direct")),
    "vagalume": ("Vagalume", ("vagalume_language",)),
    "chatgpt": (
        "ChatGPT",
        ("codex_language", "lyrics_semantic_review", "title_semantics"),
    ),
}


def service_coverage(session, tracks):
    """Faixas distintas com correspondência válida; lê só campos pequenos do cache."""
    spotify = {t.uri: t for t in tracks if is_spotify_track(t)}
    providers = {
        p: key for key, (_, names) in DASHBOARD_SERVICES.items() for p in names
    }
    found = {key: set() for key in DASHBOARD_SERVICES}
    enriched = set()
    tag_coverage = {key: set() for key in ("track", "album", "artist")}
    query = select(
        Evidence.track_uri,
        Evidence.provider,
        Evidence.payload["_identity"].as_string(),
        Evidence.payload["_album"].as_string(),
        Evidence.payload["scope"].as_string(),
        *[
            func.json_array_length(Evidence.payload[key])
            for key in ("tags", "album_tags", "artist_tags")
        ],
    ).where(
        Evidence.provider.in_(list(providers)),
        Evidence.error == "",
        Evidence.payload["matched"].as_boolean().is_(True),
        func.coalesce(Evidence.payload["dependency_missing"].as_boolean(), False).is_(
            False
        ),
    )
    for uri, provider, identity, album, scope, *counts in session.execute(query):
        track = spotify.get(uri)
        if track is None or (identity and identity != recording_key(track)):
            continue
        if (
            (provider == "discogs" or scope == "release")
            and album is not None
            and album != track.album
        ):
            continue
        found[providers[provider]].add(uri)
        direct, album_tags, artist_tags = counts
        if direct and direct > 0:
            tag_scope = (
                "album"
                if scope == "release"
                else "artist" if scope == "artist" else "track"
            )
            tag_coverage[tag_scope].add(uri)
        if album_tags and album_tags > 0:
            tag_coverage["album"].add(uri)
        if artist_tags and artist_tags > 0:
            tag_coverage["artist"].add(uri)
        if any(count and count > 0 for count in counts):
            enriched.add(uri)
    return found, enriched, tag_coverage


def generated_genre_playlists(playlists):
    """Playlists por gênero que já tiveram publicação concluída no Spotify."""

    def includes_genre(rule):
        if not isinstance(rule, dict):
            return False
        if rule.get("field") in {"genre", "subgenre"} and rule.get("op", "is") == "is":
            return True
        return any(includes_genre(child) for child in rule.get("children", []))

    return [
        p for p in playlists if p.spotify_id and p.synced_at and includes_genre(p.rules)
    ]
