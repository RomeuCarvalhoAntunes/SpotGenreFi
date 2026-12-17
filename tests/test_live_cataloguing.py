"""Transações e threads reais com dados de domínio; sem respostas remotas simuladas."""

from concurrent.futures import ThreadPoolExecutor
import re
import threading

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.catalog import catalog_query
from app.cataloguing import CONTEXT_REASON, review_category
from app.config import Settings
from app.db import bump
from app.main import create_app
from app.models import Evidence, Job, SourceAttempt, Track


def seed_track(db, uri="local:domain"):
    with db.session() as session:
        session.add(
            Track(
                uri=uri,
                title="Domain",
                artists=[{"name": "Credit"}],
                manual_language="en",
            )
        )
        session.flush()
        session.add(
            Evidence(
                track_uri=uri,
                provider="lastfm",
                payload={"matched": True, "scope": "recording", "tags": ["pop"]},
            )
        )


def active_collection(service, kind="classify"):
    service.work_lock.acquire()
    service.running_kind = kind
    service.running_job = "domain-collection"
    with service.db.session() as session:
        session.add(Job(id=service.running_job, kind=kind))


def stop_collection(service):
    service.running_job = service.running_kind = None
    service.work_lock.release()


def test_cached_cataloguing_runs_during_collection_without_network_queries(tmp_path):
    app = create_app(Settings(tmp_path))
    service = app.state.service
    seed_track(service.db)
    active_collection(service)
    try:
        summary = service.classify_cached()
        assert summary["changed"] == 1 and service.work_lock.locked()
        with service.db.session() as session:
            track = session.get(Track, "local:domain")
            assert track.status == "automatic" and track.genre_id == "pop-int"
            assert session.scalar(select(func.count()).select_from(SourceAttempt)) == 0
        assert service.classify_cached()["changed"] == 0
    finally:
        stop_collection(service)


def test_late_source_result_cannot_overwrite_confirmed_review(tmp_path):
    app = create_app(Settings(tmp_path))
    service = app.state.service
    seed_track(service.db)
    active_collection(service)
    reviewed = threading.Event()

    def late_source():
        assert reviewed.wait(5)
        service.record_source_result(
            "local:domain",
            "musicbrainz",
            "matched",
            {
                "matched": True,
                "scope": "recording",
                "tags": ["jazz"],
                "recording_date": "2010",
            },
            "https://musicbrainz.org",
        )

    try:
        service.classify_cached()
        with ThreadPoolExecutor(max_workers=1) as pool:
            worker = pool.submit(late_source)
            service.confirm("local:domain", "rock-int", "en", "2001")
            reviewed.set()
            worker.result(timeout=5)
        with service.db.session() as session:
            track = session.get(Track, "local:domain")
            assert (
                track.status,
                track.genre_id,
                track.manual_language,
                track.manual_date,
            ) == ("confirmed", "rock-int", "en", "2001")
            assert track.recording_date == "2010"
            assert track.release_date == "2001"
            assert session.scalar(select(func.count()).select_from(SourceAttempt)) == 1
    finally:
        stop_collection(service)


def test_source_arrival_immediately_catalogues_track_before_other_sources(tmp_path):
    app = create_app(Settings(tmp_path))
    service = app.state.service
    with service.db.session() as session:
        session.add(
            Track(
                uri="local:arrival",
                title="Domain",
                artists=[{"name": "Credit"}],
                manual_language="en",
            )
        )
    active_collection(service)
    try:
        service.record_source_result(
            "local:arrival",
            "lastfm",
            "matched",
            {"matched": True, "scope": "recording", "tags": ["pop"]},
            "https://www.last.fm",
        )
        with service.db.session() as session:
            assert session.get(Track, "local:arrival").status == "automatic"
            assert session.get(Job, "domain-collection").processed == 0
            assert session.scalar(select(func.count()).select_from(Evidence)) == 1
    finally:
        stop_collection(service)


def test_ui_review_during_collection_and_stale_manual_form_protection(tmp_path):
    app = create_app(Settings(tmp_path))
    service = app.state.service
    seed_track(service.db)
    active_collection(service)
    try:
        with TestClient(app) as client:
            page = client.get("/track/local%3Adomain").text
            csrf = re.search(r'name="csrf-token" content="([^"]+)"', page)[1]
            stamp = re.search(r'name="review_token" value="([^"]+)"', page)[1]
            assert "data-review disabled" not in page
            assert client.get("/api/progress").json()["review_available"]
            data = {
                "csrf": csrf,
                "review_token": stamp,
                "genre_id": "pop-int",
                "language": "en",
            }
            assert client.post("/track/local%3Adomain", data=data).status_code == 200
            assert (
                client.post(
                    "/track/local%3Adomain", data={**data, "genre_id": "rock-int"}
                ).status_code
                == 400
            )
            assert (
                client.post("/settings/backup", data={"csrf": csrf}).status_code == 400
            )
    finally:
        stop_collection(service)


def test_review_is_blocked_during_import_and_remote_writes(tmp_path):
    app = create_app(Settings(tmp_path))
    service = app.state.service
    seed_track(service.db)
    for kind in ("import", "sync", "cleanup"):
        active_collection(service, kind)
        try:
            with pytest.raises(ValueError):
                service.confirm("local:domain", "pop-int", "en")
        finally:
            with service.db.session() as session:
                session.delete(session.get(Job, "domain-collection"))
            stop_collection(service)


def test_review_filters_share_the_same_categories_as_display(tmp_path):
    app = create_app(Settings(tmp_path))
    db = app.state.db
    rows = [
        Track(
            uri="local:language",
            title="Domain",
            status="suggested",
            language="pt",
            suggestions=["pop-br"],
        ),
        Track(
            uri="local:conflict",
            title="Domain",
            status="suggested",
            language="en",
            suggestions=["pop-int", "rock-int"],
        ),
        Track(
            uri="local:context",
            title="Domain",
            status="suggested",
            language="en",
            reason=CONTEXT_REASON,
            suggestions=["pop-int"],
        ),
        Track(uri="local:missing", title="Domain", status="suggested", language="und"),
    ]
    with db.session() as session:
        session.add_all(rows)
    with db.session() as session:
        for track in rows:
            filtered = list(
                session.scalars(
                    catalog_query(session, review_reason=review_category(track))
                )
            )
            assert [t.uri for t in filtered] == [track.uri]


def test_language_preview_survives_other_track_updates_but_rejects_selected_changes(
    tmp_path,
):
    app = create_app(Settings(tmp_path))
    service = app.state.service
    with service.db.session() as session:
        session.add(Track(uri="local:pt", title="Domain", language="pt"))
    active_collection(service)
    try:
        with TestClient(app) as client:
            page = client.get("/review/portuguese").text
            csrf = re.search(r'name="csrf-token" content="([^"]+)"', page)[1]

            def prepare():
                response = client.post(
                    "/review/portuguese/preview",
                    data={"csrf": csrf, "all": "1"},
                    follow_redirects=False,
                )
                assert response.status_code == 303
                return response.headers["location"].rsplit("/", 1)[-1]

            preview = prepare()
            with service.db.session() as session:
                bump(session)
            assert (
                client.post(
                    "/review/portuguese/confirm/" + preview, data={"csrf": csrf}
                ).status_code
                == 200
            )
            with service.db.session() as session:
                t = session.get(Track, "local:pt")
                t.manual_language = ""
                t.language = "pt"
            preview = prepare()
            with service.db.session() as session:
                session.add(
                    Evidence(
                        track_uri="local:pt",
                        provider="lastfm",
                        payload={"matched": True, "tags": ["pop"]},
                    )
                )
            assert (
                client.post(
                    "/review/portuguese/confirm/" + preview, data={"csrf": csrf}
                ).status_code
                == 400
            )
    finally:
        stop_collection(service)
