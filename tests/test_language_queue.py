import re

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.config import Settings
from app.db import revision
from app.db import set_setting
from app.language_detection import LANGUAGE_ANALYSIS_VERSION
from app.main import create_app
from app.models import CatalogDecision, Evidence, SourceAttempt, Track, Job
from app.routes_languages import language_queue


def seed(app):
    with app.state.db.session() as session:
        for key, language in [
            ("old", "mul"),
            ("new", "mul"),
            ("short", "und"),
            ("no-lyrics", "und"),
            ("portuguese", "pt"),
            ("manual", "en"),
            ("fixed", "mul"),
        ]:
            track = Track(
                uri="domain:" + key,
                title="Domain " + key,
                artists=[{"name": "Credit"}],
                language=language,
                manual_language="en" if key == "manual" else "",
            )
            session.add(track)
            session.flush()
            payload = {
                "matched": key != "no-lyrics",
                "record_id": 123,
                "language": language,
            }
            if key == "new":
                payload["language_analysis_version"] = LANGUAGE_ANALYSIS_VERSION
            session.add(
                Evidence(track_uri=track.uri, provider="lrclib", payload=payload)
            )
            if key == "fixed":
                session.add(
                    CatalogDecision(
                        track_uri=track.uri,
                        identity="domain",
                        input_hash="domain",
                        engine_version="rules-3",
                        taxonomy_revision=1,
                        manual_language="",
                        result={},
                    )
                )


def test_reprocessing_excludes_current_analyses_missing_lyrics_and_protected_decisions(
    tmp_path,
):
    app = create_app(Settings(tmp_path))
    seed(app)
    with app.state.db.session() as session:
        queue = language_queue(session)
        assert {t.uri for t in queue["reprocess"]} == {"domain:old", "domain:short"}
        assert [t.uri for t in queue["portuguese"]] == ["domain:portuguese"]
        assert [t.uri for t in queue["missing"]] == ["domain:no-lyrics"]
        assert [t.uri for t in queue["search_missing"]] == ["domain:no-lyrics"]
        before = revision(session)
    with TestClient(app) as client:
        page = client.get("/languages")
        assert (
            page.status_code == 200 and "Reprocessar todas as 2 pendentes" in page.text
        )
        # A decisão fixa não entra no reprocessamento, mas permanece visível
        # para uma revisão explícita de idioma.
        assert "domain%3Afixed" in page.text
        assert "Definir idiomas com dados salvos" in page.text
        assert client.post("/languages/reprocess").status_code == 403
        assert client.post("/languages/search-missing").status_code == 403
        csrf = re.search(r'name="csrf-token" content="([^"]+)"', page.text)[1]
        assert (
            client.post(
                "/languages/reprocess", data={"csrf": csrf, "limit": "bad"}
            ).status_code
            == 400
        )
        app.state.service.work_lock.acquire()
        app.state.service.running_kind = "classify"
        try:
            assert (
                client.post(
                    "/languages/reprocess", data={"csrf": csrf, "limit": "50"}
                ).status_code
                == 400
            )
        finally:
            app.state.service.running_kind = None
            app.state.service.work_lock.release()
    with app.state.db.session() as session:
        assert (
            revision(session) == before
            and session.scalar(select(SourceAttempt)) is None
        )


def test_resume_does_not_restart_completed_language_work(tmp_path):
    from app.providers import LRCLIB_QUERY_VERSION

    app = create_app(Settings(tmp_path))
    seed(app)
    for marker, uri in (
        ("language_reprocess", "domain:new"),
        ("language_search_missing", "domain:no-lyrics"),
    ):
        with app.state.db.session() as session:
            if marker == "language_search_missing":
                source = session.scalar(
                    select(Evidence).where(Evidence.track_uri == uri)
                )
                source.payload = {
                    **source.payload,
                    "query_version": LRCLIB_QUERY_VERSION,
                }
            job = Job(id="domain:" + marker, kind="classify", state="stopped")
            session.add(job)
            set_setting(
                session,
                "job:" + job.id,
                {
                    marker: True,
                    "selection": {"uris": [uri]},
                    "providers": {"lrclib": {}},
                },
            )
        with TestClient(app) as client:
            page = client.get("/languages")
            csrf = re.search(r'name="csrf-token" content="([^"]+)"', page.text)[1]
            response = client.post(
                "/jobs/classify",
                data={"csrf": csrf, "scope": "resume"},
                follow_redirects=False,
            )
            assert response.status_code == 303 and response.headers[
                "location"
            ].startswith("/languages?")
            assert not app.state.service.work_lock.locked()
    with app.state.db.session() as session:
        assert session.scalar(select(SourceAttempt)) is None


def test_metadata_queue_reuses_verified_identity_and_skips_completed_checks(tmp_path):
    from app.language_metadata import METADATA_LANGUAGE_VERSION

    app = create_app(Settings(tmp_path))
    seed(app)
    with app.state.db.session() as session:
        for key in ("old", "new", "fixed", "manual", "no-lyrics"):
            session.add(
                Evidence(
                    track_uri="domain:" + key,
                    provider="musicbrainz",
                    payload={
                        "matched": True,
                        "scope": "recording",
                        "recording_id": "12345678-1234-1234-1234-123456789012",
                        **(
                            {"language_metadata_version": METADATA_LANGUAGE_VERSION}
                            if key == "new"
                            else {}
                        ),
                        **({"recording_id": "invalid"} if key == "no-lyrics" else {}),
                    },
                )
            )
    with app.state.db.session() as session:
        assert {t.uri for t in language_queue(session)["metadata"]} == {
            "domain:old",
            "domain:fixed",
        }
    with TestClient(app) as client:
        page = client.get("/languages")
        csrf = re.search(r'name="csrf-token" content="([^"]+)"', page.text)[1]
        assert client.post("/languages/query-metadata").status_code == 403
        assert (
            client.post(
                "/languages/query-metadata", data={"csrf": csrf, "limit": "bad"}
            ).status_code
            == 400
        )


def test_frozen_uncertain_language_can_be_reprocessed_without_reopening_known_or_manual(
    tmp_path,
):
    from app.classification_inputs import catalog_identity

    app = create_app(Settings(tmp_path))
    with app.state.db.session() as session:
        for key, language, manual, status, version in (
            ("uncertain", "mul", "", "automatic", ""),
            ("current", "mul", "", "automatic", LANGUAGE_ANALYSIS_VERSION),
            ("known", "en", "", "automatic", ""),
            ("manual", "mul", "en", "automatic", ""),
            ("confirmed", "mul", "", "confirmed", ""),
        ):
            track = Track(
                uri="domain:" + key,
                title="Domain",
                language=language,
                status=status,
                manual_language=manual,
                genre_id="soundtrack",
            )
            session.add(track)
            session.flush()
            session.add(
                CatalogDecision(
                    track_uri=track.uri,
                    identity=catalog_identity(track),
                    input_hash="domain",
                    engine_version="rules-3",
                    taxonomy_revision=1,
                    manual_language=manual,
                    result={"language": language, "genre_id": "soundtrack"},
                )
            )
            session.add(
                Evidence(
                    track_uri=track.uri,
                    provider="lrclib",
                    payload={
                        "matched": True,
                        "record_id": 123,
                        "language": language,
                        "language_analysis_version": version,
                    },
                )
            )
    with app.state.db.session() as session:
        assert {t.uri for t in language_queue(session)["reprocess"]} == {
            "domain:uncertain"
        }
