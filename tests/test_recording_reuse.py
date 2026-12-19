import pytest
from sqlalchemy import func, select

from app.config import Settings
from app.main import create_app
from app.models import Evidence, SourceAttempt, Track
from app.recording_reuse import reuse_verified_languages
from app.language_detection import LANGUAGE_ANALYSIS_VERSION
from app.track_data import recording_key


def seed(app):
    with app.state.db.session() as session:
        for key in ("source", "target", "outside"):
            track = Track(
                uri="domain:" + key,
                title="Domain",
                artists=[{"name": "Credit"}],
                isrc="BRABC2000001",
                duration_ms=180000,
                album=key,
            )
            session.add(track)
        session.flush()
        source = session.get(Track, "domain:source")
        session.add(
            Evidence(
                track_uri=source.uri,
                provider="lrclib",
                fetched_at="2000-01-01T00:00:00+00:00",
                url="https://lrclib.net",
                payload={
                    "matched": True,
                    "record_id": 123,
                    "language": "en",
                    "language_analysis_version": LANGUAGE_ANALYSIS_VERSION,
                    "_identity": recording_key(source),
                    "_schema": 2,
                    "lyrics": "should-not-be-copied",
                    "tags": ["not-a-lyrics-field"],
                },
            )
        )


def test_same_recording_reuses_derived_language_without_network_or_source_changes(
    tmp_path,
):
    app = create_app(Settings(tmp_path))
    seed(app)
    with app.state.db.session() as session:
        query = select(Track).where(Track.uri == "domain:target")
        assert reuse_verified_languages(session, query) == 1
        source = session.scalar(
            select(Evidence).where(Evidence.track_uri == "domain:source")
        )
        target = session.scalar(
            select(Evidence).where(Evidence.track_uri == "domain:target")
        )
        assert target.payload["language"] == "en" and target.payload[
            "_identity"
        ] == recording_key(session.get(Track, "domain:target"))
        assert target.payload["identity_method"] == "same_verified_isrc"
        assert target.fetched_at == source.fetched_at
        assert "lyrics" not in target.payload and "tags" not in target.payload
        assert "lyrics" in source.payload and "reused_recording" not in source.payload
        assert (
            session.scalar(
                select(Evidence).where(Evidence.track_uri == "domain:outside")
            )
            is None
        )
        attempt = session.scalar(select(SourceAttempt))
        assert attempt.request_count == 0 and "sem nova consulta" in attempt.message
        assert reuse_verified_languages(session, query) == 0
        assert session.scalar(select(func.count()).select_from(SourceAttempt)) == 1


@pytest.mark.parametrize(
    "changes",
    [
        {"isrc": "BRABC2000002"},
        {"title": "Domain - Live"},
        {"duration_ms": 183000},
        {"duration_ms": 0},
        {"artists": [{"name": "Other"}]},
        {"manual_language": "pt-BR"},
        {"status": "confirmed"},
    ],
)
def test_incompatible_identity_and_manual_decisions_are_not_overwritten(
    tmp_path, changes
):
    app = create_app(Settings(tmp_path))
    seed(app)
    with app.state.db.session() as session:
        target = session.get(Track, "domain:target")
        for key, value in changes.items():
            setattr(target, key, value)
        assert (
            reuse_verified_languages(
                session, select(Track).where(Track.uri == target.uri)
            )
            == 0
        )
        assert session.scalar(select(SourceAttempt)) is None


def test_conflicting_languages_in_same_isrc_abstain(tmp_path):
    app = create_app(Settings(tmp_path))
    seed(app)
    with app.state.db.session() as session:
        other = session.get(Track, "domain:outside")
        session.add(
            Evidence(
                track_uri=other.uri,
                provider="lrclib",
                payload={
                    "matched": True,
                    "record_id": 124,
                    "language": "pt",
                    "language_analysis_version": LANGUAGE_ANALYSIS_VERSION,
                    "_identity": recording_key(other),
                    "_schema": 2,
                },
            )
        )
        assert (
            reuse_verified_languages(
                session, select(Track).where(Track.uri == "domain:target")
            )
            == 0
        )
