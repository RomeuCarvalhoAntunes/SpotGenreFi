from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.db import Database
from app.importing import commit_snapshot
from app.library_stats import library_totals
from app.models import Origin, Track, Evidence
from app.source_selection import choose_sources


def test_global_selection_is_resolved_without_posting_every_checkbox():
    assert choose_sources("playlists", [], ["one", "two"]) == {
        "liked": False,
        "playlists": ["one", "two"],
        "all_playlists": True,
    }
    assert choose_sources("playlists", ["liked"], ["one"])["liked"]
    assert choose_sources("all", [], ["one"])["liked"]
    assert choose_sources("selected", ["two"], ["one", "two"])["playlists"] == ["two"]
    with pytest.raises(ValueError):
        choose_sources("selected", ["unknown"], ["one"])


def test_snapshot_preserves_known_fields_and_unread_origins(tmp_path):
    db = Database(tmp_path)
    with db.session() as session:
        session.add(
            Track(
                uri="spotify:track:domain",
                title="Known title",
                artists=[{"name": "Known credit"}],
                album="Known album",
                album_date="2001",
                duration_ms=180000,
                isrc="ISRCVALUE001",
                genre_id="mpb",
                language="pt-BR",
                manual_language="pt-BR",
                status="confirmed",
            )
        )
        session.flush()
        session.add(
            Origin(
                track_uri="spotify:track:domain",
                source_id="blocked",
                source_name="Unread origin",
            )
        )
    commit_snapshot(
        db,
        [
            (
                "read",
                "Read origin",
                {
                    "track": {
                        "uri": "spotify:track:domain",
                        "album": None,
                        "artists": None,
                        "duration_ms": None,
                        "external_ids": None,
                    }
                },
            )
        ],
        ["read"],
    )
    with db.session() as session:
        track = session.get(Track, "spotify:track:domain")
        assert track.album == "Known album" and track.isrc == "ISRCVALUE001"
        assert (
            track.artists == [{"name": "Known credit"}] and track.duration_ms == 180000
        )
        assert track.genre_id == "mpb" and track.status == "confirmed"
        assert {row.source_id for row in session.scalars(select(Origin))} == {
            "read",
            "blocked",
        }
    with pytest.raises(ValueError):
        commit_snapshot(db, [], [])
    with db.session() as session:
        session.add(
            Evidence(
                track_uri="spotify:track:domain",
                provider="musicbrainz",
                payload={"matched": True, "tags": ["pop"]},
            )
        )
    commit_snapshot(
        db,
        [
            (
                "read",
                "Read origin",
                {"item": {"uri": "spotify:track:domain", "name": "Known title - Live"}},
            )
        ],
        ["read"],
    )
    with db.session() as session:
        from app.evidence import fresh

        evidence = session.scalar(
            select(Evidence).where(Evidence.provider == "musicbrainz")
        )
        assert not fresh(evidence, track=session.get(Track, "spotify:track:domain"))
    db.engine.dispose()


def test_unique_shared_and_duplicate_counts_have_distinct_meanings():
    tracks = [
        SimpleNamespace(uri=uri, isrc=isrc, title=title)
        for uri, isrc, title in [
            ("one", "CODE", "Domain"),
            ("two", "CODE", "Domain"),
            ("three", "CODE", "Domain - Live"),
        ]
    ]
    origins = [
        SimpleNamespace(track_uri=uri, source_id=source)
        for uri, source in [
            ("one", "liked"),
            ("one", "playlist"),
            ("two", "playlist"),
            ("three", "playlist"),
        ]
    ]
    result = library_totals(tracks, origins)
    assert result["unique_tracks"] == 3
    assert result["shared_tracks"] == 1 and result["repeated_occurrences"] == 1
    assert result["possible_duplicates"] == 1
    assert result["source_occurrences"] == 4


def test_repeated_positions_are_counted_without_duplicating_tracks(tmp_path):
    from app.db import get_setting

    db = Database(tmp_path)
    entry = {"item": {"uri": "spotify:track:domain", "name": "Domain"}}
    commit_snapshot(
        db,
        [("playlist", "Playlist", entry), ("playlist", "Playlist", entry)],
        ["playlist"],
    )
    with db.session() as session:
        tracks = list(session.scalars(select(Track)))
        origins = list(session.scalars(select(Origin)))
        stats = library_totals(tracks, origins, get_setting(session, "origin_stats"))
        assert len(tracks) == len(origins) == 1
        assert stats["repeated_within_sources"] == 1
        assert stats["source_entries"] == 2
    db.engine.dispose()
