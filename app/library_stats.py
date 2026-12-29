"""Contagens da biblioteca importada, sem unir gravações automaticamente."""

from collections import Counter, defaultdict

from app.enrichment import version_terms


def duplicate_groups(tracks):
    """Uma referência e suas possíveis repetições, com o mesmo critério do total."""
    recordings = defaultdict(list)
    for track in tracks:
        if track.isrc:
            key = (
                track.isrc.strip().upper(),
                tuple(sorted(version_terms(track.title))),
            )
            recordings[key].append(track)
    return [
        sorted(group, key=lambda t: (getattr(t, "imported_at", "") or "", t.uri))
        for _, group in sorted(recordings.items())
        if len(group) > 1
    ]


def library_totals(tracks, origins, source_stats=None):
    occurrences = Counter(origin.track_uri for origin in origins)
    groups = duplicate_groups(tracks)
    source_stats = source_stats or {}
    origin_counts = Counter(origin.source_id for origin in origins)
    all_sources = set(origin_counts) | set(source_stats)
    complete_counts = all(source in source_stats for source in all_sources)
    return {
        "source_entries": (
            sum(source_stats[source]["occurrences"] for source in all_sources)
            if complete_counts
            else None
        ),
        "repeated_within_sources": (
            sum(
                source_stats.get(source, {}).get("duplicates", 0)
                for source in all_sources
            )
            if complete_counts
            else None
        ),
        "unique_tracks": len(tracks),
        "source_occurrences": sum(
            source_stats.get(source, {}).get("occurrences", origin_counts[source])
            for source in all_sources
        ),
        "shared_tracks": sum(count > 1 for count in occurrences.values()),
        "repeated_occurrences": sum(
            max(0, count - 1) for count in occurrences.values()
        ),
        "duplicate_groups": len(groups),
        "possible_duplicates": sum(len(group) - 1 for group in groups),
        "imported_sources": len(all_sources),
        "imported_playlists": len(all_sources - {"liked"}),
        "liked_imported": origin_counts.get("liked", 0),
    }
