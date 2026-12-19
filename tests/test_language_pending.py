from sqlalchemy import select
from app.config import Settings
from app.main import create_app
from app.models import Evidence, Track
from app.language_pending import pending_language_reasons


def test_pending_reasons_separate_absence_short_text_mixed_and_conflicting_sources(
    tmp_path,
):
    app = create_app(Settings(tmp_path))
    with app.state.db.session() as session:
        for key, payload in (
            ("absent", {"matched": False}),
            (
                "short",
                {
                    "matched": True,
                    "language": "und",
                    "language_analysis_version": "lyrics-2",
                },
            ),
            (
                "mixed",
                {
                    "matched": True,
                    "language": "mul",
                    "language_analysis_version": "lyrics-2",
                },
            ),
            (
                "conflict",
                {
                    "matched": True,
                    "language": "en",
                    "language_analysis_version": "lyrics-2",
                },
            ),
        ):
            session.add(Track(uri="domain:" + key, title="Domain", language="und"))
            session.flush()
            session.add(
                Evidence(track_uri="domain:" + key, provider="lrclib", payload=payload)
            )
        session.add(
            Evidence(
                track_uri="domain:conflict",
                provider="musicbrainz",
                payload={"matched": True, "language": "es"},
            )
        )
    with app.state.db.session() as session:
        reasons, counts = pending_language_reasons(
            session, list(session.scalars(select(Track)))
        )
        assert reasons == {
            "domain:absent": "no_match",
            "domain:short": "insufficient",
            "domain:mixed": "no_dominant",
            "domain:conflict": "conflict",
        }
        assert sum(counts.values()) == 4
        assert pending_language_reasons(session, []) == ({}, {})
