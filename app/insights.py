"""Indicadores de apresentação calculados apenas com o catálogo local."""

from collections import Counter

from app.domain import LANGUAGES, catalogued


def dashboard_insights(
    tracks, genres, counts, playlists, taxonomy_revision, analysis_job
):
    accepted = [
        track for track in tracks if catalogued(track, genres, taxonomy_revision)
    ]
    language_counts = Counter(track.language for track in tracks)
    audited = Counter(track.review_result for track in tracks if track.review_result)
    reviewed = audited["correct"] + audited["corrected"]
    primary = sorted(
        (
            genre
            for genre in genres.values()
            if not genre.parents and not genre.archived
        ),
        key=lambda genre: (-counts[genre.id]["accepted"], genre.name),
    )
    spotify = [
        track
        for track in tracks
        if not track.local and not track.uri.startswith("spotify:local:")
    ]
    spotify_accepted = [
        track
        for track in accepted
        if not track.local and not track.uri.startswith("spotify:local:")
    ]
    return {
        "spotify_total": len(spotify),
        "local_total": len(tracks) - len(spotify),
        "spotify_languages_identified": sum(
            track.language not in {"und", "mul"} for track in spotify
        ),
        "spotify_catalogued": len(spotify_accepted),
        "coverage": round(len(accepted) / len(tracks) * 100) if tracks else 0,
        "new": sum(
            bool(
                analysis_job
                and track.classified_at
                and track.classified_at >= analysis_job.created_at
            )
            for track in accepted
        ),
        "genre_count": sum(counts[genre.id]["accepted"] > 0 for genre in primary),
        "profile_count": sum(not genre.archived for genre in genres.values()),
        "reviewed": reviewed,
        "review_agreement": (
            round(audited["correct"] / reviewed * 100) if reviewed else None
        ),
        "playlists_active": sum(playlist.enabled for playlist in playlists),
        "playlists_synced": sum(
            playlist.enabled and playlist.state == "synced" for playlist in playlists
        ),
        "genre_ranking": [
            {"id": genre.id, "name": genre.name, "count": counts[genre.id]["accepted"]}
            for genre in primary
            if counts[genre.id]["accepted"]
        ][:6],
        "languages": [
            {"id": code, "name": LANGUAGES.get(code, code), "count": count}
            for code, count in sorted(
                language_counts.items(), key=lambda item: (-item[1], item[0])
            )
        ],
        "recent": [
            {
                "uri": track.uri,
                "title": track.title,
                "artists": track.artist_names,
                "genre": genres[track.genre_id].name,
                "status": track.status,
            }
            for track in sorted(
                (track for track in accepted if track.classified_at),
                key=lambda track: (track.classified_at, track.uri),
                reverse=True,
            )[:5]
        ],
    }
