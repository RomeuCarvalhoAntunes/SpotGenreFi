"""Resultados persistentes, repetição e independência da ordem das evidências."""

from datetime import datetime, timezone
from itertools import permutations
import json

from sqlalchemy import select

from app.cataloguing import classify_saved
from app.classification_inputs import input_fingerprint, recording_date
from app.classifier import classify
from app.config import Settings
from app.db import Database, bump, get_setting, set_setting
from app.main import create_app
from app.models import CatalogDecision, Evidence, Genre, Track


def seed(db):
    with db.session() as session:
        session.add(
            Track(
                uri="domain:stable",
                title="Domain",
                artists=[{"name": "Credit"}],
                album="Album",
                manual_language="en",
            )
        )
        session.flush()
        session.add_all(
            [
                Evidence(
                    track_uri="domain:stable",
                    provider="lastfm",
                    payload={
                        "matched": True,
                        "tags": ["pop", "unmapped"],
                        "scope": "recording",
                    },
                ),
                Evidence(
                    track_uri="domain:stable",
                    provider="musicbrainz",
                    payload={
                        "matched": True,
                        "recording_date": "2001",
                        "tags": ["pop"],
                    },
                ),
                Evidence(
                    track_uri="domain:stable",
                    provider="listenbrainz",
                    payload={
                        "matched": True,
                        "recording_date": "2020",
                        "tags": ["pop"],
                    },
                ),
            ]
        )


def signature(session):
    track = session.get(Track, "domain:stable")
    decision = session.get(CatalogDecision, track.uri)
    return (
        track.status,
        track.genre_id,
        track.language,
        track.recording_date,
        tuple(track.suggestions),
        track.reason,
        track.classified_at,
        decision.input_hash if decision else None,
        decision.created_at if decision else None,
    )


def test_same_evidence_produces_same_decision_and_hash_in_every_order(tmp_path):
    db = Database(tmp_path)
    seed(db)
    with db.session() as session:
        track = session.get(Track, "domain:stable")
        genres = {g.id: g for g in session.scalars(select(Genre))}
        evidence = list(session.scalars(select(Evidence)))
        as_of = datetime.now(timezone.utc)
        decisions, hashes, dates = set(), set(), set()
        for order in permutations(evidence):
            result = classify(track, order, genres, as_of=as_of)
            decisions.add(json.dumps(result.__dict__, sort_keys=True))
            hashes.add(
                input_fingerprint(
                    track, order, dict(reversed(list(genres.items()))), as_of
                )
            )
            dates.add(recording_date(order, track, as_of))
        assert len(decisions) == len(hashes) == 1 and dates == {"2001"}
        original = next(iter(hashes))
        evidence[0].payload = {
            **evidence[0].payload,
            "tags": ["unmapped", "pop", "pop"],
        }
        evidence[0].fetched_at = "2000-01-01T00:00:00+00:00"
        assert input_fingerprint(track, evidence, genres, as_of) == original


def test_catalogue_survives_25_restarts_without_changing_decisions(tmp_path):
    db = Database(tmp_path)
    seed(db)
    with db.session() as session:
        first = classify_saved(session, select(Track), seal=True)
        expected = signature(session)
        assert first["fixed"] == 1
    db.engine.dispose()
    for _ in range(25):
        db = Database(tmp_path)
        with db.session() as session:
            result = classify_saved(session, select(Track), seal=True)
            assert result["changed"] == 0
            assert signature(session) == expected
        db.engine.dispose()


def test_new_sources_and_expiration_cannot_silently_replace_fixed_genre(tmp_path):
    db = Database(tmp_path)
    seed(db)
    with db.session() as session:
        classify_saved(session, select(Track), seal=True)
        expected = signature(session)
        item = session.scalar(
            select(Evidence).where(Evidence.provider == "listenbrainz")
        )
        item.payload = {"matched": True, "tags": ["rock"], "recording_date": "1990"}
        session.add(
            Evidence(
                track_uri="domain:stable",
                provider="discogs",
                fetched_at="2000-01-01T00:00:00+00:00",
                payload={
                    "matched": True,
                    "soundtrack": True,
                    "_album": "Previous album",
                },
            )
        )
    with db.session() as session:
        assert classify_saved(session, select(Track), seal=True)["changed"] == 0
        assert signature(session) == expected
        bump(session, taxonomy=True)
    with db.session() as session:
        classify_saved(session, select(Track), seal=True)
        assert signature(session) == expected
        result = classify_saved(session, select(Track), seal=True, refresh=True)
        assert result["changed"] == 1
        assert session.get(Track, "domain:stable").status == "suggested"
        session.flush()
        assert session.get(CatalogDecision, "domain:stable") is None


def test_manual_decision_overrides_fixed_result_and_cannot_be_recatalogued(tmp_path):
    app = create_app(Settings(tmp_path))
    service = app.state.service
    seed(service.db)
    assert service.classify_cached(seal=True)["fixed"] == 1
    service.confirm("domain:stable", "rock-int", "en", "2002")
    assert service.classify_cached(seal=True, refresh=True)["confirmed_preserved"] == 1
    with service.db.session() as session:
        track = session.get(Track, "domain:stable")
        assert (track.status, track.genre_id, track.language, track.release_date) == (
            "confirmed",
            "rock-int",
            "en",
            "2002",
        )
        assert session.get(CatalogDecision, track.uri) is None


def test_migration_from_v2_and_restore_preserve_catalogue(tmp_path):
    db = Database(tmp_path)
    seed(db)
    with db.session() as session:
        set_setting(session, "schema_version", {"number": 2})
    with db.engine.begin() as conn:
        CatalogDecision.__table__.drop(conn)
    db.engine.dispose()
    migrated = Database(tmp_path)
    backup = next((tmp_path / "backups").glob("*.sqlite3"))
    with migrated.session() as session:
        assert get_setting(session, "schema_version")["number"] == 4
        assert classify_saved(session, select(Track), seal=True)["fixed"] == 1
    migrated.restore(backup.name)
    with migrated.session() as session:
        assert get_setting(session, "schema_version")["number"] == 4
        assert session.get(Track, "domain:stable") is not None
        assert session.get(CatalogDecision, "domain:stable") is None


def test_explicit_language_resolution_refines_frozen_language_only(tmp_path):
    from app.classification_inputs import catalog_identity

    app = create_app(Settings(tmp_path))
    service = app.state.service
    with service.db.session() as session:
        track = Track(
            uri="domain:language-only",
            title="Domain",
            artists=[],
            status="automatic",
            language="und",
            genre_id="soundtrack",
            recording_date="2001",
            manual_date="2002",
        )
        session.add(track)
        session.flush()
        session.add(
            CatalogDecision(
                track_uri=track.uri,
                identity=catalog_identity(track),
                input_hash="old",
                engine_version="rules-3",
                taxonomy_revision=1,
                manual_language="",
                result={
                    "status": "automatic",
                    "language": "und",
                    "genre_id": "soundtrack",
                    "recording_date": "2001",
                    "suggestions": [],
                    "reason": "Fixed",
                },
            )
        )
        session.add(
            Evidence(
                track_uri=track.uri,
                provider="lastfm",
                payload={"matched": True, "scope": "recording", "tags": ["brazilian"]},
            )
        )
    service.classify_cached(seal=True)
    with service.db.session() as session:
        assert session.get(Track, "domain:language-only").language == "und"
    summary = service.resolve_language_data()
    assert summary["languages_changed"] == summary["refined_catalogued_languages"] == 1
    with service.db.session() as session:
        track = session.get(Track, "domain:language-only")
        assert (
            track.status,
            track.language,
            track.genre_id,
            track.recording_date,
            track.manual_date,
        ) == ("automatic", "pt-BR", "soundtrack", "2001", "2002")
        assert session.get(CatalogDecision, track.uri).result["language"] == "pt-BR"
        stamp = track.classified_at
    assert service.resolve_language_data()["languages_changed"] == 0
    with service.db.session() as session:
        assert session.get(Track, "domain:language-only").classified_at == stamp


def test_successful_language_task_refines_only_the_completed_recording(tmp_path):
    app = create_app(Settings(tmp_path))
    service = app.state.service
    with service.db.session() as session:
        for key in ("one", "two"):
            session.add(Track(uri="domain:" + key, title="Domain", manual_date="2002"))
            session.flush()
            session.add(
                Evidence(
                    track_uri="domain:" + key,
                    provider="discogs",
                    payload={"matched": True, "soundtrack": True},
                )
            )
    service.classify_cached(seal=True)
    for key in ("one", "two"):
        service.record_source_result(
            "domain:" + key,
            "lrclib",
            "matched",
            {
                "matched": True,
                "language": "en",
                "language_analysis_version": "lyrics-2",
            },
            "https://lrclib.net",
        )
    service.classify_one("domain:one", seal=True)
    with service.db.session() as session:
        assert session.get(Track, "domain:one").language == "und"
        before = {
            key: session.get(Track, "domain:" + key).classified_at
            for key in ("one", "two")
        }
    service.classify_one("domain:one", seal=True, refine_language=True)
    with service.db.session() as session:
        one, two = (session.get(Track, "domain:" + key) for key in ("one", "two"))
        assert (one.language, two.language) == ("en", "und")
        assert one.genre_id == two.genre_id == "soundtrack"
        assert one.recording_date == two.recording_date == ""
        assert one.manual_date == two.manual_date == "2002"
        assert session.get(CatalogDecision, one.uri).result["language"] == "en"
        assert two.classified_at == before["two"]
        stamp = one.classified_at
    service.classify_one("domain:one", seal=True, refine_language=True)
    with service.db.session() as session:
        assert session.get(Track, "domain:one").classified_at == stamp
