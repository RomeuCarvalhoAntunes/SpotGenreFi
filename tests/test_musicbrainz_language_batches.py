from sqlalchemy import select

from app.config import Settings
from app.enrichment import Enricher
from app.language_workflow import LanguageWorkflow
from app.language_decisions import pending_work
from app.models import Evidence, Track
from app.providers import LRCLIB_QUERY_VERSION
from app.db import get_setting
from app.evidence import SourceError
from tests.test_language_workflow import setup_job, RECORDING, WORK


def test_batch_search_requires_complete_results_and_validates_each_recording(
    tmp_path, monkeypatch
):
    client = Enricher(Settings(tmp_path, contact="test@example.invalid"))
    tracks = [
        Track(
            uri="domain:one",
            title="Domain",
            artists=[{"name": "Credit"}],
            duration_ms=180000,
        ),
        Track(
            uri="domain:two",
            title="Other Domain",
            artists=[{"name": "Other Credit"}],
            duration_ms=190000,
        ),
    ]
    data = {
        "count": 2,
        "recordings": [
            {
                "id": RECORDING,
                "title": "Domain",
                "length": 180000,
                "artist-credit": [{"artist": {"name": "Credit"}}],
                "relations": [],
            },
            {
                "id": WORK,
                "title": "Other Domain (Live)",
                "length": 190000,
                "artist-credit": [{"artist": {"name": "Other Credit"}}],
            },
        ],
    }
    calls = []

    def request(url, params):
        calls.append(params)
        return data

    monkeypatch.setattr(client, "request", request)
    try:
        result = client.musicbrainz_search_many(tracks)
        assert len(calls) == 1 and " OR " in calls[0]["query"]
        assert result[tracks[0].uri][0]["matched"]
        assert "language_metadata_version" not in result[tracks[0].uri][0]
        assert not result[tracks[1].uri][0]["matched"]
        data["count"] = 101
        assert client.musicbrainz_search_many(tracks) is None
    finally:
        client.http.close()


def test_missing_identities_use_one_batch_and_do_not_repeat_individual_searches(
    tmp_path, monkeypatch
):
    _, service = setup_job(tmp_path)
    with service.db.session() as session:
        session.add(
            Track(
                uri="domain:second", title="Second Domain", artists=[{"name": "Credit"}]
            )
        )
        session.flush()
        for uri in ("domain:test", "domain:second"):
            session.add(
                Evidence(
                    track_uri=uri,
                    provider="lrclib",
                    payload={"matched": False, "query_version": LRCLIB_QUERY_VERSION},
                )
            )
    calls = []

    def search(tracks):
        calls.append(len(tracks))
        service.enricher.context.metadata = {"requests": 1, "http_status": 200}
        return {
            t.uri: (
                {"matched": False, "language_search_strategy": "lucene-batch-1"},
                "https://musicbrainz.org",
            )
            for t in tracks
        }

    monkeypatch.setattr(service.enricher, "musicbrainz_search_many", search)
    monkeypatch.setattr(
        service.enricher,
        "musicbrainz",
        lambda *a: (_ for _ in ()).throw(AssertionError("Individual search repeated")),
    )
    LanguageWorkflow(service, service.running_job).run()
    assert calls == [2]
    with service.db.session() as session:
        assert not pending_work(session)
        assert all(t.language == "und" for t in session.scalars(select(Track)))
        report = get_setting(session, "language_workflow_report")
        assert report["providers"]["musicbrainz"]["requests"] == 1
        assert report["protected_fields_preserved"]


def test_absent_work_metadata_is_reused_without_expiration(tmp_path):
    _, service = setup_job(tmp_path)
    with service.db.session() as session:
        track = session.get(Track, "domain:test")
        evidence = Evidence(
            provider="musicbrainz",
            error="",
            payload={
                "matched": True,
                "recording_id": RECORDING,
                "language_metadata_version": "work-language-1",
                "language_metadata_work_ids": [],
                "language_metadata_candidates": [],
                "language_metadata_ambiguous": False,
            },
        )
        assert LanguageWorkflow(service, service.running_job).cached(
            track, "musicbrainz", evidence
        )


def test_global_outage_pauses_only_musicbrainz_after_three_failed_batches(
    tmp_path, monkeypatch
):
    _, service = setup_job(tmp_path)
    with service.db.session() as session:
        for i in range(39):
            session.add(
                Track(
                    uri=f"domain:batch-{i}",
                    title=f"Domain {i}",
                    artists=[{"name": "Credit"}],
                )
            )
        session.flush()
        for track in session.scalars(select(Track)):
            session.add(
                Evidence(
                    track_uri=track.uri,
                    provider="lrclib",
                    payload={"matched": False, "query_version": LRCLIB_QUERY_VERSION},
                )
            )
    calls = []

    def unavailable(tracks):
        calls.append(len(tracks))
        service.enricher.context.metadata = {
            "requests": 3,
            "http_status": 503,
            "failures": 3,
        }
        raise SourceError("unavailable", "Service unavailable", 503)

    monkeypatch.setattr(service.enricher, "musicbrainz_search_many", unavailable)
    LanguageWorkflow(service, service.running_job).run()
    assert calls == [10, 10, 10]
    assert service.enricher.provider_events["musicbrainz"].is_set()
    assert not service.enricher.provider_events["wikidata"].is_set()
    assert not service.enricher.provider_events["lrclib"].is_set()
    with service.db.session() as session:
        report = get_setting(session, "language_workflow_report")
        assert report["finished"] and report["failed_tracks"] == 40
        assert report["providers"]["musicbrainz"]["requests"] == 9
        assert len(pending_work(session)) == 40
