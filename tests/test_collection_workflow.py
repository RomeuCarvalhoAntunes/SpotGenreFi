"""Coleta e revisão de idioma preservam os gêneros até uma classificação explícita."""

import time


from app.config import Settings
from app.db import get_setting
from app.main import create_app
from app.models import CatalogDecision, Evidence, Job, Track
from app.track_data import recording_key


def wait_for_job(service, job_id):
    deadline = time.monotonic() + 5
    while service.work_lock.locked() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert not service.work_lock.locked()
    with service.db.session() as session:
        assert session.get(Job, job_id).state == "done"


def test_collection_reuses_metadata_without_classifying_until_requested(tmp_path):
    app = create_app(Settings(tmp_path))
    service = app.state.service
    with service.db.session() as session:
        track = Track(
            uri="domain:collected", title="Collected", artists=[{"name": "Credit"}]
        )
        session.add(track)
        session.flush()
        session.add(
            Evidence(
                track_uri=track.uri,
                provider="lastfm",
                payload={
                    "matched": True,
                    "scope": "recording",
                    "tags": ["pop", "english"],
                    "recording_date": "2010",
                    "_identity": recording_key(track),
                },
            )
        )
    selection = {"uris": ["domain:collected"]}
    job_id = service.start(
        "classify", selection=selection, providers=["lastfm"], collect_only=True
    )
    wait_for_job(service, job_id)
    with service.db.session() as session:
        track = session.get(Track, "domain:collected")
        assert (track.language, track.recording_date) == ("en", "2010")
        assert track.genre_id is None and track.status == "pending"
        assert session.get(CatalogDecision, track.uri) is None
        assert get_setting(session, "job:" + job_id)["collect_only"] is True
    service.classify_cached(selection, seal=True)
    with service.db.session() as session:
        track = session.get(Track, "domain:collected")
        assert track.genre_id == "pop-int" and track.status == "automatic"
        assert session.get(CatalogDecision, track.uri) is not None


def test_arriving_metadata_preserves_manual_genre_and_date(tmp_path):
    app = create_app(Settings(tmp_path))
    service = app.state.service
    with service.db.session() as session:
        session.add(
            Track(
                uri="domain:manual",
                title="Manual",
                status="confirmed",
                genre_id="rock-int",
                language="en",
                manual_language="en",
                manual_date="2000",
            )
        )
    service.execution = {"collect_only": True}
    service.record_source_result(
        "domain:manual",
        "musicbrainz",
        "matched",
        {
            "matched": True,
            "tags": ["jazz"],
            "language": "en",
            "recording_date": "2015",
        },
        "https://musicbrainz.org",
    )
    with service.db.session() as session:
        track = session.get(Track, "domain:manual")
        assert (track.status, track.genre_id, track.manual_date) == (
            "confirmed",
            "rock-int",
            "2000",
        )
        assert track.recording_date == "2015"
