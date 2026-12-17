"""Montagem determinística e rotas locais, sem clientes remotos simulados."""

from copy import deepcopy
import json
import re
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import func, select

from app.config import Settings
from app.db import Database, bump, revision
from app.domain import matches, playlist_tracks
from app.main import create_app
from app.models import Genre, Origin, Playlist, Preview, SourceAttempt, Track
from app.playlist_builder import assemble, source_context, validate_definition


def track(uri, **values):
    defaults = dict(
        uri=uri,
        title=uri,
        artists=[{"name": "Crédito"}],
        album="Álbum",
        genre_id="rock-int",
        language="en",
        status="confirmed",
        classification_revision=0,
        playable=True,
        local=False,
        manual_date="",
        recording_date="",
        album_date="2001",
        duration_ms=180000,
        liked_at=None,
        imported_at="2026-01-01T00:00:00+00:00",
        isrc="",
    )
    return Track(**(defaults | values))


@pytest.fixture
def genres(tmp_path):
    db = Database(tmp_path)
    with db.session() as session:
        return {item.id: item for item in session.scalars(select(Genre))}


def test_rules_filter_tracks_not_artists_and_inherit_only_dominant_parent(genres):
    hybrid = next(item for item in genres.values() if len(item.parents) > 1)
    other_parent = next(
        parent for parent in hybrid.parents if parent != hybrid.dominant
    )
    item = track("domain:hybrid", genre_id=hybrid.id)
    assert matches(item, {"field": "genre", "value": hybrid.dominant}, genres)
    assert not matches(item, {"field": "genre", "value": other_parent}, genres)
    a = track(
        "domain:a",
        title="Canção de Teste",
        artists=[{"name": "Crédito A"}, {"name": "Crédito B"}],
    )
    assert matches(a, {"field": "artist", "value": "credito b", "op": "is"}, genres)
    assert matches(a, {"field": "title", "value": "CANCAO", "op": "contains"}, genres)
    assert not matches(
        a, {"field": "artist", "value": "credito b", "op": "not_contains"}, genres
    )
    assert a.genre_id == "rock-int"


def test_ranges_unknown_values_negation_and_sources(genres):
    item = track("domain:a")
    origins = [SimpleNamespace(track_uri=item.uri, source_id="liked")]
    sources = source_context(origins)
    rules = {
        "mode": "all",
        "children": [
            {"field": "liked", "value": True},
            {"field": "source", "value": "liked"},
            {"field": "duration", "value": [3, 3]},
            {"field": "year", "value": [2001, 2001]},
            {"field": "status", "value": "automatic", "op": "is_not"},
            {"field": "album", "value": "album", "op": "is"},
        ],
    }
    validate_definition(rules, genres)
    assert matches(item, rules, genres, sources)
    assert not matches(item, rules, genres, {})
    missing = track("domain:unknown", album_date="", duration_ms=0)
    for field in ("year", "duration"):
        assert not matches(
            missing, {"field": field, "value": [1, 10], "op": "not_between"}, genres
        )


def test_assembly_counts_partition_catalog_and_keeps_pending_out(genres):
    items = [
        track("domain:keep"),
        track("domain:excluded", title="Live version"),
        track("domain:wrong", language="es"),
        track("domain:pending", status="suggested"),
        track("domain:stale", status="automatic", classification_revision=0),
        track("domain:unavailable", playable=False),
        track("domain:local", local=True),
    ]
    rules = {
        "mode": "all",
        "children": [{"field": "language", "value": "en"}],
        "exclude": {"mode": "any", "children": [{"field": "title", "value": "live"}]},
    }
    result = assemble(items, rules, genres, taxonomy_revision=1)
    assert [item.uri for item in result.tracks] == ["domain:keep"]
    assert result.excluded == dict(
        unavailable=2, review=2, rules=1, excluded=1, duplicate=0, limit=0
    )
    assert result.total == len(result.tracks) + sum(result.excluded.values())


@pytest.mark.parametrize("direction", ["asc", "desc"])
def test_multikey_order_unknown_dates_last_and_limit(genres, direction):
    items = [
        track("domain:z", title="Z", album_date="2001"),
        track("domain:a", title="A", album_date="2001"),
        track("domain:old", album_date="1990"),
        track("domain:missing", album_date=""),
    ]
    rules = {
        "mode": "all",
        "children": [],
        "sort": [
            {"field": "release_date", "direction": direction},
            {"field": "title", "direction": "asc"},
        ],
    }
    expected = (
        ["domain:old", "domain:a", "domain:z", "domain:missing"]
        if direction == "asc"
        else ["domain:a", "domain:z", "domain:old", "domain:missing"]
    )
    assert [
        item.uri for item in assemble(reversed(items), rules, genres).tracks
    ] == expected
    limited = assemble(items, rules | {"limit": 2}, genres)
    assert [item.uri for item in limited.tracks] == expected[:2]
    assert limited.excluded["limit"] == 2
    assert limited.duration_ms == 360000


def test_optional_deduplication_requires_valid_isrc_and_same_version(genres):
    items = [
        track("domain:a", isrc="BRABC2000001"),
        track("domain:b", isrc="brabc2000001"),
        track("domain:live", title="A recording live", isrc="BRABC2000001"),
        track("domain:bad1", isrc="invalid"),
        track("domain:bad2", isrc="invalid"),
    ]
    rules = {
        "mode": "all",
        "children": [],
        "sort": [{"field": "title", "direction": "asc"}],
    }
    assert len(assemble(items, rules, genres).tracks) == 5
    result = assemble(items, rules | {"deduplicate": "isrc", "limit": 3}, genres)
    assert result.excluded["duplicate"] == 1 and result.excluded["limit"] == 1
    assert result.tracks[0].uri == "domain:live"
    assert "domain:a" in {item.uri for item in result.tracks}
    assert "domain:b" not in {item.uri for item in result.tracks}


def test_legacy_order_and_shared_sync_selection(genres):
    items = [
        track("domain:a", title="A"),
        track("domain:z", title="Z"),
        track("domain:old", album_date="1999"),
    ]
    legacy = {"mode": "all", "children": [{"field": "genre", "value": "rock-int"}]}
    assert [item.uri for item in playlist_tracks(items, legacy, genres)] == [
        "domain:z",
        "domain:a",
        "domain:old",
    ]
    rules = legacy | {"sort": [{"field": "title", "direction": "asc"}], "limit": 1}
    original = deepcopy(rules)
    assert (
        playlist_tracks(items, rules, genres) == assemble(items, rules, genres).tracks
    )
    assert rules == original


@pytest.mark.parametrize(
    "options",
    [
        {"sort": []},
        {"sort": [{"field": "bogus", "direction": "asc"}]},
        {"sort": [{"field": "title", "direction": "asc"}] * 2},
        {"limit": True},
        {"limit": 0},
        {"limit": 10001},
        {"deduplicate": "title"},
        {"exclude": {"mode": "all", "children": []}},
        {"children": [{"field": "year", "value": [2001, 2000]}]},
        {"children": [{"field": "duration", "value": [0, float("nan")]}]},
        {"children": [{"field": "language", "value": "en", "op": []}]},
        {"children": [{"field": "status", "value": "pending"}]},
    ],
)
def test_invalid_options_are_rejected(genres, options):
    with pytest.raises(ValueError):
        validate_definition({"mode": "all", "children": []} | options, genres)


def test_drafts_preview_pagination_and_expiry_during_collection(tmp_path):
    app = create_app(Settings(tmp_path))
    db, service = app.state.db, app.state.service
    with db.session() as session:
        session.add_all(track(f"domain:{index:03}") for index in range(105))
        session.flush()
        session.add(
            Origin(
                track_uri="domain:000",
                source_id="liked",
                source_name="Músicas curtidas",
            )
        )
    service.work_lock.acquire()
    service.running_kind = "classify"
    try:
        with TestClient(app) as client:
            page = client.get("/playlists/new")
            assert page.status_code == 200 and "Conferir montagem" in page.text
            token = re.search(r'name="csrf-token" content="([^"]+)"', page.text)[1]
            rules = {
                "mode": "all",
                "children": [],
                "sort": [{"field": "title", "direction": "asc"}],
            }
            form = {
                "csrf": token,
                "name": "Domain selection",
                "rules": json.dumps(rules),
                "enabled": "1",
            }
            with db.session() as session:
                before = revision(session)["number"]
            response = client.post(
                "/playlists/preview-local", data=form, follow_redirects=False
            )
            assert response.status_code == 303
            url = response.headers["location"]
            assert client.get(url).text.count('class="track-with-cover"') == 100
            assert (
                client.get(url + "?offset=100").text.count('class="track-with-cover"')
                == 5
            )
            with db.session() as session:
                assert revision(session)["number"] == before
                assert session.scalar(select(func.count()).select_from(Playlist)) == 0
                bump(session)  # A coleta pode continuar sem invalidar esta simulação.
            assert client.get(url).status_code == 200
            assert client.post("/playlists/save", data=form).status_code == 200
            with db.session() as session:
                saved = session.scalar(select(Playlist))
                assert saved.rules == rules and saved.spotify_id is None
                saved.state = "synced"
            assert (
                client.post(
                    "/playlists/save", data=form | {"id": str(saved.id)}
                ).status_code
                == 200
            )
            with db.session() as session:
                assert session.get(Playlist, saved.id).state == "synced"
            assert (
                client.post(
                    "/playlists/save",
                    data=form | {"id": str(saved.id), "name": "Changed"},
                ).status_code
                == 200
            )
            assert client.get(f"/playlists/{saved.id}").status_code == 200
            service.running_kind = "sync"
            assert client.post("/playlists/save", data=form).status_code == 400
            with db.session() as session:
                assert session.get(Playlist, saved.id).state == "pending"
                preview = session.get(Preview, url.rsplit("/", 1)[-1])
                preview.created_at = "2000-01-01T00:00:00+00:00"
                assert (
                    session.scalar(select(func.count()).select_from(SourceAttempt)) == 0
                )
            assert client.get(url).status_code == 400
            assert (
                client.post("/execute/" + preview.id, data={"csrf": token}).status_code
                == 400
            )
    finally:
        service.running_kind = None
        service.work_lock.release()
