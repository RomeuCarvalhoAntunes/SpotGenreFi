"""Contratos de domínio e pipeline real com SQLite; sem clientes remotos simulados."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import time
import re

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select

from app.analysis import Analyzer
from app.calibration import tags_for
from app.catalog_sources import discogs_payload, listenbrainz_payload, valid_mbid
from app.classifier import classify
from app.config import Settings
from app.db import get_setting
from app.evidence import SourceError, fresh
from app.main import create_app
from app.models import Evidence, Genre, Job, SourceAttempt, Track
from app.providers import PROVIDERS, resolve_providers
from app.track_data import recording_key

MBID = "00000000-0000-0000-0000-000000000001"


def wait_job(service):
    deadline = time.monotonic() + 8
    while service.work_lock.locked() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert not service.work_lock.locked()


def test_listenbrainz_uses_only_recording_tags_and_keeps_provenance():
    payload = listenbrainz_payload(
        MBID,
        {
            MBID: {
                "tag": {
                    "recording": [
                        {"tag": "pop", "count": 2},
                        {"tag": "rock", "count": 0},
                    ],
                    "artist": [{"tag": "jazz", "count": 100}],
                    "release_group": [{"tag": "blues", "count": 100}],
                }
            }
        },
    )
    assert payload["tags"] == ["pop"]
    assert payload["scope"] == "recording"
    assert payload["source_family"] == "musicbrainz"
    assert listenbrainz_payload(MBID, {})["matched"] is False
    with pytest.raises(SourceError):
        listenbrainz_payload(MBID, {MBID: {"tag": {"recording": "invalid"}}})
    assert valid_mbid(MBID) and not valid_mbid("../../recording")
    assert resolve_providers(["listenbrainz"]) == ("musicbrainz", "listenbrainz")
    with pytest.raises(ValueError):
        resolve_providers([])


def test_discogs_requires_album_track_credit_and_version_match():
    track = SimpleNamespace(
        title="Domain", album="Album", artists=[{"name": "Credit"}], duration_ms=180000
    )
    release = {
        "id": 1,
        "title": "Album",
        "artists": [{"name": "Credit (2)"}],
        "genres": ["Pop"],
        "styles": ["Indie Pop"],
        "tracklist": [{"title": "Domain", "duration": "3:00", "type_": "track"}],
    }
    payload, url = discogs_payload(track, [release])
    assert payload["matched"] and payload["scope"] == "release"
    assert payload["album_tags"] == ["Indie Pop", "Pop"]
    assert "tags" not in payload and "soundtrack" not in payload
    assert url.endswith("/release/1")
    for changes in (
        {"title": "Other album"},
        {"artists": [{"name": "Other credit"}]},
        {"tracklist": [{"title": "Domain - Live", "duration": "3:00"}]},
        {"tracklist": [{"title": "Domain", "duration": "3:15"}]},
    ):
        assert discogs_payload(track, [{**release, **changes}])[0]["matched"] is False
    assert (
        discogs_payload(track, [release, {**release, "id": 2, "styles": ["Jazz"]}])[0][
            "matched"
        ]
        is False
    )
    # Compilações precisam de créditos explícitos na faixa, não do artista genérico do álbum.
    compilation = {**release, "artists": [{"name": "Various"}]}
    assert not discogs_payload(track, [compilation])[0]["matched"]
    compilation["tracklist"] = [{"title": "Domain", "artists": [{"name": "Credit"}]}]
    assert discogs_payload(track, [compilation])[0]["matched"]


def test_release_context_never_accepts_or_trains_a_genre_automatically(tmp_path):
    app = create_app(Settings(tmp_path))
    with app.state.db.session() as session:
        genres = {g.id: g for g in session.scalars(select(Genre))}
    track = SimpleNamespace(
        uri="local:domain",
        title="Domain",
        artists=[{"name": "Credit"}],
        manual_language="en",
        duration_ms=0,
        isrc="",
    )
    evidence = SimpleNamespace(
        provider="discogs",
        error="",
        fetched_at=datetime.now(timezone.utc).isoformat(),
        payload={
            "matched": True,
            "scope": "release",
            "album_tags": ["pop"],
            "tags": ["pop"],
        },
    )
    decision = classify(track, [evidence], genres)
    assert decision.status == "suggested"
    assert "pop-int" in decision.candidates
    assert tags_for([evidence], track) == set()
    evidence.payload = {
        "matched": True,
        "scope": "recording",
        "source_family": "musicbrainz",
        "tags": ["pop"],
    }
    evidence.provider = "listenbrainz"
    assert classify(track, [evidence], genres).status == "automatic"
    assert tags_for([evidence], track) == {"pop"}
    evidence.fetched_at = (datetime.now(timezone.utc) - timedelta(days=365)).isoformat()
    evidence.payload["_identity"] = recording_key(track)
    assert fresh(evidence, track=track)
    evidence.payload["dependency_missing"] = True
    assert not fresh(evidence, track=track)
    app.state.db.engine.dispose()


def test_dependent_provider_finishes_multiple_windows_without_network_or_lost_tracks(
    tmp_path,
):
    # Entradas locais sem créditos exercitam a abstenção real antes de qualquer HTTP.
    app = create_app(Settings(tmp_path, contact="developer@example.org"))
    service = app.state.service
    with service.db.session() as session:
        for index in range(15):
            session.add(Track(uri=f"local:domain:{index}", title="Domain"))
    job_id = service.start("classify", providers=["listenbrainz", "discogs"])
    wait_job(service)
    with service.db.session() as session:
        job = session.get(Job, job_id)
        assert job.state == "done" and job.processed == job.total == 15
        attempts = list(session.scalars(select(SourceAttempt)))
        assert sum(a.provider == "listenbrainz" for a in attempts) == 15
        assert sum(a.request_count for a in attempts) == 0
        assert all(
            a.outcome == "configuration" for a in attempts if a.provider == "discogs"
        )
        execution = get_setting(session, "job:" + job_id)
        assert set(execution["providers"]) == {"listenbrainz", "discogs", "musicbrainz"}
        assert execution["active"] == {}
        assert execution["providers"]["listenbrainz"]["skipped"] == 15
        assert execution["providers"]["listenbrainz"]["done"] == 0
        assert all(
            a.http_status is None for a in attempts if a.provider == "listenbrainz"
        )
    service.db.engine.dispose()


def test_new_providers_reuse_identity_cache_and_preserve_manual_classification(
    tmp_path,
):
    app = create_app(Settings(tmp_path))
    service = app.state.service
    with service.db.session() as session:
        track = Track(
            uri="local:domain",
            title="Domain",
            status="confirmed",
            genre_id="mpb",
            manual_language="pt-BR",
            language="pt-BR",
        )
        session.add(track)
        session.flush()
        session.add(
            Evidence(
                track_uri=track.uri,
                provider="musicbrainz",
                payload={
                    "matched": True,
                    "recording_id": MBID,
                    "_identity": recording_key(track),
                },
            )
        )
    # Last.fm e LRCLIB não participam. Discogs ausente precisa ser diagnosticado mesmo em faixa confirmada.
    job_id = service.start("classify", providers=["musicbrainz", "discogs"])
    wait_job(service)
    with service.db.session() as session:
        assert session.get(Job, job_id).total == 1
        track = session.get(Track, "local:domain")
        assert track.status == "confirmed" and track.genre_id == "mpb"
        attempts = list(session.scalars(select(SourceAttempt)))
        assert [a.provider for a in attempts] == ["discogs"]
        assert attempts[0].outcome == "configuration"
    analyzer = Analyzer(service, None, providers=["listenbrainz"])
    service.enricher.provider_events["listenbrainz"].set()
    assert (
        analyzer.query("listenbrainz", [track], {track.uri: MBID})[track.uri][0]
        == "paused"
    )
    service.db.engine.dispose()


def test_provider_controls_and_configuration_render_without_secrets(tmp_path):
    settings = replace(
        Settings(tmp_path), discogs_token="domain-secret-not-for-rendering"
    )
    app = create_app(settings)
    with TestClient(app) as client:
        analysis = client.get("/analysis").text
        settings_page = client.get("/settings").text
        for provider in PROVIDERS:
            assert f'data-stop-provider="{provider}"' in analysis
        assert "ListenBrainz" in settings_page and "Discogs" in settings_page
        assert settings.discogs_token not in analysis + settings_page
    app.state.db.engine.dispose()


def test_resume_honors_new_provider_selection_instead_of_previous_sources(tmp_path):
    app = create_app(Settings(tmp_path, contact="developer@example.org"))
    service = app.state.service
    with service.db.session() as session:
        session.add(Track(uri="local:domain", title="Domain"))
    service.start("classify", providers=["musicbrainz"])
    wait_job(service)
    with TestClient(app) as client:
        page = client.get("/analysis")
        csrf = re.search(r'name="csrf-token" content="([^"]+)"', page.text)[1]
        response = client.post(
            "/jobs/classify",
            data={
                "csrf": csrf,
                "scope": "resume",
                "providers_present": "1",
                "providers": ["listenbrainz", "discogs"],
            },
            follow_redirects=False,
        )
        assert response.status_code == 303
        wait_job(service)
    with service.db.session() as session:
        job = session.scalar(select(Job).order_by(Job.created_at.desc()))
        assert job.state == "done"
        execution = get_setting(session, "job:" + job.id)
        assert set(execution["providers"]) == {"musicbrainz", "listenbrainz", "discogs"}
    service.db.engine.dispose()


def test_discogs_context_has_no_time_expiry_but_album_changes_invalidate_it(tmp_path):
    track = SimpleNamespace(
        uri="local:domain",
        title="Domain",
        artists=[],
        isrc="",
        duration_ms=0,
        album="Album",
    )
    now = datetime.now(timezone.utc)
    evidence = SimpleNamespace(
        provider="discogs",
        error="",
        fetched_at=now.isoformat(),
        payload={
            "matched": True,
            "_identity": recording_key(track),
            "_album": track.album,
            "album_tags": ["pop"],
            "source_fetched_at": (now - timedelta(hours=5)).isoformat(),
        },
    )
    assert fresh(evidence, now=now, track=track)
    assert fresh(evidence, now=now + timedelta(days=365), track=track)
    track.album = "Another album"
    assert not fresh(evidence, now=now, track=track)
    app = create_app(Settings(tmp_path))
    with app.state.db.session() as session:
        session.add(Track(uri=track.uri, title=track.title, album="Album"))
        session.flush()
        session.add(
            Evidence(
                track_uri=track.uri,
                provider="discogs",
                payload={
                    "matched": True,
                    "scope": "release",
                    "album_tags": ["domain-expired-style"],
                    "source_fetched_at": (now - timedelta(hours=7)).isoformat(),
                },
                url="https://www.discogs.com/release/1",
            )
        )
    with TestClient(app) as client:
        page = client.get("/track/local%3Adomain")
        assert page.status_code == 200
        assert "domain-expired-style" in page.text
        assert "aguardam atualização" not in page.text
        assert "Data provided by Discogs" in page.text
    app.state.db.engine.dispose()


def test_musicbrainz_payload_accepts_only_recording_tags_and_positive_numeric_votes():
    from app.catalog_sources import musicbrainz_payload

    identity = "e97f805a-ab48-4c52-855e-07049142113d"
    data = {
        "id": identity,
        "tags": [
            {"name": "pop", "count": 1},
            {"name": "invalid", "count": "1"},
            {"name": "invalid", "count": True},
            {"name": "downvoted", "count": -1},
        ],
        "genres": [{"name": "rock", "count": 2}],
        "artist-credit": [{"artist": {"tags": [{"name": "jazz", "count": 5}]}}],
        "first-release-date": "2001",
    }
    payload = musicbrainz_payload(data)
    assert payload["tags"] == ["pop", "rock"]
    assert payload["recording_id"] == identity
    assert payload["recording_date"] == "2001"
    assert payload["scope"] == "recording" and payload["source_family"] == "musicbrainz"


def test_stopped_batch_preserves_missing_dependency_without_assigning_a_failure(
    tmp_path,
):
    from concurrent.futures import ThreadPoolExecutor

    app = create_app(Settings(tmp_path))
    service = app.state.service
    service.execution = {
        "providers": {"listenbrainz": {"state": "ready"}},
        "active": {},
    }
    tracks = [
        Track(uri="local:known", title="Domain", artists=[{"name": "Credit"}]),
        Track(uri="local:unknown", title="Domain", artists=[{"name": "Credit"}]),
    ]
    service.enricher.gates["api.listenbrainz.org"].defer(30)
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            worker = pool.submit(
                Analyzer(service, None, providers=["listenbrainz"]).query,
                "listenbrainz",
                tracks,
                {tracks[0].uri: MBID},
            )
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                with service.progress_lock:
                    waiting = any(
                        e["state"] == "waiting"
                        for e in service.execution.get("events", [])
                    )
                if waiting:
                    break
                time.sleep(0.01)
            assert waiting
            service.enricher.provider_events["listenbrainz"].set()
            results = worker.result(timeout=3)
        assert results[tracks[0].uri][0] == "paused"
        assert results[tracks[1].uri][0] == "skipped"
        assert results[tracks[1].uri][1]["dependency_missing"]
        assert results[tracks[1].uri][3] is None
        assert results[tracks[1].uri][4]["metadata"] == {}
    finally:
        service.enricher.http.close()
