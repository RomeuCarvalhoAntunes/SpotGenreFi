import re
import threading
import time

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.config import Settings
from app.evidence import SourceError
from app.jobs import OperationStopped
from app.language_direct import DirectLanguageWorkflow
from app.language_workflow import protected_digest
from app.main import create_app
from app.models import Evidence, Job, Track
from app.wikidata_direct import (
    DIRECT_PROVIDER,
    direct_keys,
    direct_pending,
    direct_query,
    parse_direct_languages,
    direct_payload,
)


def setup_direct(tmp_path, count=2):
    app = create_app(Settings(tmp_path))
    service = app.state.service
    service.running_job, service.running_kind = "direct-test", "classify"
    service.execution = {
        "language_task": "direct",
        "providers": {DIRECT_PROVIDER: {"state": "ready", "done": 0, "errors": 0}},
    }
    with service.db.session() as session:
        session.add(Job(id="direct-test", kind="classify"))
        for i in range(count):
            session.add(
                Track(
                    uri="spotify:track:" + str(i).zfill(22),
                    title="Domain",
                    artists=[{"name": "Credit"}],
                    isrc="USABC" + str(i).zfill(7),
                    genre_id="mpb",
                    manual_date="2001",
                )
            )
        session.add(
            Track(uri="spotify:track:" + "z" * 22, title="Known", language="en")
        )
        session.add(
            Track(
                uri="spotify:local:Credit:Album:Local:180", title="Deferred", local=True
            )
        )
    return app, service


def rows(keys, *, language="en"):
    return {key: [{"language": language, "entity": "Q1"}] for key in keys}


def test_keys_do_not_require_musicbrainz_and_local_files_are_deferred(tmp_path):
    _, service = setup_direct(tmp_path)
    with service.db.session() as session:
        pending = direct_pending(session)
        assert len(pending) == 2
        assert {kind for kind, _ in direct_keys(pending[0])} == {"spotify", "isrc"}
        assert not direct_keys(
            session.get(Track, "spotify:local:Credit:Album:Local:180")
        )


def test_direct_query_rejects_names_injection_invalid_isrc_and_oversized_batches():
    assert "P2207" in direct_query([("spotify", "a" * 22)])
    assert "P1243" in direct_query([("isrc", "USABC0000001")])
    for keys in (
        [("artist", "a" * 22)],
        [("spotify", "Name")],
        [("isrc", 'USABC0000001" OR')],
        [("isrc", "usabc0000001")],
        [("spotify", str(i).zfill(22)) for i in range(51)],
    ):
        with pytest.raises(ValueError):
            direct_query(keys)


def test_qualified_identity_partial_language_and_conflicts_are_not_guessed():
    key = ("spotify", "a" * 22)
    row = {
        "kind": {"value": key[0]},
        "identifier": {"value": key[1]},
        "item": {"value": "http://www.wikidata.org/entity/Q1"},
        "code": {"value": "en"},
        "qualifiedIdentity": {"value": "false"},
    }
    data = {"results": {"bindings": [row]}}
    assert (
        direct_payload([key], parse_direct_languages(data, [key]))["language"] == "en"
    )
    row["qualifiedIdentity"]["value"] = "true"
    assert direct_payload([key], parse_direct_languages(data, [key]))["conflict"]
    row["qualifiedIdentity"]["value"] = "false"
    row["part"] = {"value": "http://www.wikidata.org/entity/Q2"}
    assert direct_payload([key], parse_direct_languages(data, [key]))["conflict"]
    result = direct_payload(
        [key],
        {key: [{"language": "en", "entity": "Q1"}, {"language": "es", "entity": "Q2"}]},
    )
    assert result["conflict"] and "language" not in result


def test_workflow_uses_only_wikidata_and_preserves_genres_dates_and_local_files(
    tmp_path, monkeypatch
):
    _, service = setup_direct(tmp_path)
    with service.db.session() as session:
        before = protected_digest(session)
    calls = []

    def query(keys):
        calls.append(keys)
        service.enricher.context.metadata = {"requests": 1, "http_status": 200}
        return rows(keys)

    monkeypatch.setattr(service.enricher, "wikidata_many", query)
    monkeypatch.setattr(
        service.enricher,
        "musicbrainz",
        lambda *args: pytest.fail("MusicBrainz must not be queried"),
    )
    monkeypatch.setattr(
        service.enricher,
        "lrclib",
        lambda *args, **kwargs: pytest.fail("LRCLIB must not be queried"),
    )
    DirectLanguageWorkflow(service, "direct-test").run()
    assert len(calls) == 1 and len(calls[0]) == 4
    with service.db.session() as session:
        assert protected_digest(session) == before
        assert not direct_pending(session)
        assert session.get(Track, "spotify:track:" + "0" * 22).language == "en"
        assert (
            session.get(Track, "spotify:local:Credit:Album:Local:180").language == "und"
        )
        assert session.get(Track, "spotify:track:" + "z" * 22).language == "en"


def test_negative_results_are_cached_and_only_new_identifiers_reopen_work(
    tmp_path, monkeypatch
):
    _, service = setup_direct(tmp_path)
    calls = []

    def query(keys):
        calls.append(keys)
        return {key: [] for key in keys}

    monkeypatch.setattr(service.enricher, "wikidata_many", query)
    DirectLanguageWorkflow(service, "direct-test").run()
    DirectLanguageWorkflow(service, "direct-test").run()
    assert len(calls) == 1
    with service.db.session() as session:
        assert not direct_pending(session)
        source = session.scalar(
            select(Evidence).where(Evidence.provider == DIRECT_PROVIDER)
        )
        source.fetched_at = "2000-01-01T00:00:00+00:00"
        assert not direct_pending(session)
        track = session.get(Track, "spotify:track:" + "0" * 22)
        track.isrc = "USABC9999999"
        session.flush()
        assert len(direct_pending(session)) == 1


def test_stop_and_resume_keep_completed_batches(tmp_path, monkeypatch):
    _, service = setup_direct(tmp_path, count=30)
    calls = []

    def query(keys):
        assert len(keys) <= 50
        calls.append(keys)
        return {key: [] for key in keys}

    monkeypatch.setattr(service.enricher, "wikidata_many", query)
    progress = service.progress

    def stop_after_batch(job, **values):
        progress(job, **values)
        if values.get("processed", 0):
            service.cancel_event.set()

    monkeypatch.setattr(service, "progress", stop_after_batch)
    with pytest.raises(OperationStopped):
        DirectLanguageWorkflow(service, "direct-test").run()
    assert len(calls) == 1
    service.cancel_event.clear()
    monkeypatch.setattr(service, "progress", progress)
    with service.db.session() as session:
        assert len(direct_pending(session)) == 5
    DirectLanguageWorkflow(service, "direct-test").run()
    assert len(calls) == 2


def test_failed_lookup_keeps_previous_evidence_and_remains_retryable(
    tmp_path, monkeypatch
):
    _, service = setup_direct(tmp_path)
    with service.db.session() as session:
        session.add(
            Evidence(
                track_uri="spotify:track:" + "0" * 22,
                provider="wikidata",
                payload={"matched": False, "reason": "Previous lookup"},
            )
        )

    def unavailable(keys):
        raise SourceError("unavailable", "Unavailable", 503)

    monkeypatch.setattr(service.enricher, "wikidata_many", unavailable)
    DirectLanguageWorkflow(service, "direct-test").run()
    with service.db.session() as session:
        assert len(direct_pending(session)) == 2
        old = session.scalar(select(Evidence).where(Evidence.provider == "wikidata"))
        assert old.payload == {"matched": False, "reason": "Previous lookup"}


def test_language_screen_and_bulk_confirmation_exclude_local_files(tmp_path):
    app, service = setup_direct(tmp_path)
    with TestClient(app) as client:
        page = client.get("/languages")
        assert (
            page.status_code == 200
            and "Buscar 2 idiomas por identificadores" in page.text
        )
        assert "1 arquivos locais" in page.text
        assert "1 de 3" in page.text
        assert "Deferred" not in page.text
        assert client.post("/languages/lookup-identifiers").status_code == 403
        csrf = re.search(r'name="csrf-token" content="([^"]+)"', page.text)[1]
        response = client.post(
            "/tracks/language",
            data={
                "csrf": csrf,
                "language": "en",
                "all_filtered": "1",
                "filters": '{"language":"unresolved"}',
                "return_to": "/languages",
            },
            follow_redirects=False,
        )
        assert response.status_code == 303
    with service.db.session() as session:
        assert (
            session.get(Track, "spotify:local:Credit:Album:Local:180").language == "und"
        )
        assert session.get(Track, "spotify:track:" + "0" * 22).language == "en"


def test_http_action_dispatches_the_direct_job_and_generates_a_report(
    tmp_path, monkeypatch
):
    app = create_app(Settings(tmp_path))
    service = app.state.service
    with service.db.session() as session:
        session.add(Track(uri="spotify:track:" + "a" * 22, title="Domain", artists=[]))
    monkeypatch.setattr(service.enricher, "wikidata_many", lambda keys: rows(keys))
    with TestClient(app) as client:
        page = client.get("/languages")
        csrf = re.search(r'name="csrf-token" content="([^"]+)"', page.text)[1]
        response = client.post(
            "/languages/lookup-identifiers", data={"csrf": csrf}, follow_redirects=False
        )
        assert response.status_code == 303
        deadline = time.monotonic() + 5
        while service.work_lock.locked() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert not service.work_lock.locked()
        with service.db.session() as session:
            job = session.scalar(select(Job))
            assert job.state == "done"
            assert session.get(Track, "spotify:track:" + "a" * 22).language == "en"
            report_id = job.id
        assert client.get("/analysis/report/" + report_id).status_code == 200
