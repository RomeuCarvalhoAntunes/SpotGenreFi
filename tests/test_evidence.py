"""Contratos de domínio e SQLite real; nenhuma resposta remota simulada."""

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.db import Database, get_setting, set_setting
from app.enrichment import decode_reply
from app.evidence import SourceError, fresh, save_result
from app.models import (
    Evidence,
    Track,
    SourceAttempt,
    RuleTrial,
    CalibrationItem,
    CalibrationSample,
)


def test_provider_error_categories():
    assert (
        decode_reply("lastfm", 200, {"error": 6, "message": "Track not found"}) is None
    )
    assert decode_reply("lrclib", 404, {}) is None
    for status, payload, outcome in [
        (200, {"error": 10}, "authorization"),
        (403, {"error": 33}, "authorization"),
        (200, {"error": 29}, "rate_limit"),
        (503, {}, "unavailable"),
        (200, [], "invalid_response"),
    ]:
        with pytest.raises(SourceError) as error:
            decode_reply("lastfm", status, payload)
        assert error.value.outcome == outcome
        assert error.value.http_status == status


def test_failed_and_diagnostic_queries_preserve_good_evidence(tmp_path):
    db = Database(tmp_path)
    with db.session() as session:
        session.add(Track(uri="local:domain", title="Domain input"))
    with db.session() as session:
        save_result(
            session,
            "local:domain",
            "lastfm",
            "matched",
            {"matched": True, "tags": ["pop"]},
            "",
        )
    with db.session() as session:
        original = session.scalar(select(Evidence)).fetched_at
        save_result(
            session,
            "local:domain",
            "lastfm",
            "authorization",
            {},
            "",
            error=SourceError("authorization", "Autorização rejeitada.", 403, 10),
        )
    with db.session() as session:
        save_result(
            session, "local:domain", "lastfm", "no_match", {"matched": False}, ""
        )
    with db.session() as session:
        save_result(
            session,
            "local:domain",
            "lastfm",
            "matched",
            {"matched": True, "tags": ["jazz"]},
            "",
            diagnostic=True,
        )
    with db.session() as session:
        evidence = session.scalar(select(Evidence))
        assert evidence.payload["tags"] == ["pop"]
        assert evidence.fetched_at == original
        assert fresh(evidence)
        evidence.fetched_at = (
            datetime.now(timezone.utc) - timedelta(days=31)
        ).isoformat()
        assert not fresh(evidence)
        assert len(list(session.scalars(select(SourceAttempt)))) == 4
    db.engine.dispose()


def test_v1_migration_backs_up_and_restores_old_decisions(tmp_path):
    db = Database(tmp_path)
    with db.session() as session:
        session.add(
            Track(
                uri="local:confirmed",
                title="Domain decision",
                status="confirmed",
                genre_id="mpb",
                language="pt-BR",
                manual_language="pt-BR",
            )
        )
        session.flush()
        session.add(
            Evidence(
                track_uri="local:confirmed",
                provider="lastfm",
                error="Legacy failure",
                payload={},
            )
        )
        set_setting(session, "schema_version", {"number": 1})
    with db.engine.begin() as conn:
        for model in (RuleTrial, CalibrationItem, CalibrationSample, SourceAttempt):
            model.__table__.drop(conn)
    db.engine.dispose()
    migrated = Database(tmp_path)
    backups = list((tmp_path / "backups").glob("*.sqlite3"))
    assert len(backups) == 1
    with migrated.session() as session:
        assert get_setting(session, "schema_version")["number"] == 2
        assert session.get(Track, "local:confirmed").status == "confirmed"
        attempt = session.scalar(select(SourceAttempt))
        assert attempt.outcome == "unknown" and attempt.http_status is None
    migrated.restore(backups[0].name)
    with migrated.session() as session:
        assert session.get(Track, "local:confirmed").manual_language == "pt-BR"
        assert get_setting(session, "schema_version")["number"] == 2
        assert len(list(session.scalars(select(SourceAttempt)))) == 1
    migrated.engine.dispose()
