"""Contratos de idioma: evidência, preservação, retomada e fontes em paralelo."""

import threading

import pytest
from sqlalchemy import select

from app.cataloguing import classify_saved
from app.classification_inputs import catalog_identity
from app.config import Settings
from app.db import Database, get_setting, set_setting
from app.evidence import SourceError
from app.jobs import OperationStopped
from app.language_decisions import apply_language, pending_work
from app.language_detection import LANGUAGE_ANALYSIS_VERSION, analyze_lyrics
from app.language_metadata import METADATA_LANGUAGE_VERSION, work_language_payload
from app.language_resolution import resolve_language
from app.language_workflow import LanguageWorkflow, protected_digest
from app.main import create_app
from app.models import (
    CatalogDecision,
    Evidence,
    Job,
    LanguageDecision,
    Track,
    SourceAttempt,
)
from app.providers import LANGUAGE_PROVIDERS, LRCLIB_QUERY_VERSION
from app.wikidata_languages import (
    language_query,
    parse_languages,
    lookup_keys,
    language_payload,
)

RECORDING = "12345678-1234-1234-1234-123456789012"
WORK = "12345678-1234-1234-1234-123456789013"


def setup_job(tmp_path):
    app = create_app(Settings(tmp_path, contact="test@example.invalid"))
    service = app.state.service
    service.running_job, service.running_kind = "test-language", "classify"
    service.execution = {
        "language_task": "complete",
        "providers": {
            x: {"state": "ready", "done": 0, "errors": 0} for x in LANGUAGE_PROVIDERS
        },
    }
    with service.db.session() as session:
        session.add(Job(id=service.running_job, kind="classify"))
        track = Track(
            uri="domain:test",
            title="Domain",
            artists=[{"name": "Credit"}],
            duration_ms=180000,
            genre_id="soundtrack",
            status="automatic",
            manual_date="2001",
        )
        session.add(track)
        session.flush()
        session.add(
            CatalogDecision(
                track_uri=track.uri,
                identity=catalog_identity(track),
                input_hash="genre-hash",
                engine_version="rules-3",
                taxonomy_revision=1,
                manual_language="",
                result={
                    "language": "und",
                    "genre_id": "soundtrack",
                    "status": "automatic",
                },
            )
        )
    return app, service


def test_complete_job_reuses_sources_and_never_reclassifies_genres(
    tmp_path, monkeypatch
):
    app, service = setup_job(tmp_path)
    with service.db.session() as session:
        track = session.get(Track, "domain:test")
        before = protected_digest(session)
        session.add(
            Evidence(
                track_uri=track.uri, provider="musicbrainz", payload={"matched": False}
            )
        )
    calls = []

    def lyrics(track, **kwargs):
        calls.append("lrclib")
        return {
            "matched": True,
            "language": "es",
            "record_id": 1,
            "language_analysis_version": LANGUAGE_ANALYSIS_VERSION,
        }, "https://lrclib.net"

    monkeypatch.setattr(service.enricher, "lrclib", lyrics)
    monkeypatch.setattr(
        service.enricher,
        "musicbrainz",
        lambda *a: pytest.fail("negative MB cache must be reused"),
    )
    monkeypatch.setattr(
        service.enricher, "wikidata_many", lambda *a: pytest.fail("no verified IDs")
    )
    LanguageWorkflow(service, service.running_job).run()
    with service.db.session() as session:
        assert session.get(Track, "domain:test").language == "es"
        assert session.get(CatalogDecision, "domain:test").result["language"] == "es"
        assert session.get(CatalogDecision, "domain:test").input_hash == "genre-hash"
        assert protected_digest(session) == before
        assert not pending_work(session)
        report = get_setting(session, "language_workflow_report")
        assert (
            report["finished"]
            and report["changed"] == 1
            and report["protected_fields_preserved"]
        )
        stamp = session.get(LanguageDecision, "domain:test").updated_at
        classify_saved(session, select(Track), seal=True)
        assert session.get(Track, "domain:test").language == "es"
    LanguageWorkflow(service, service.running_job).run()
    assert calls == ["lrclib"]
    with service.db.session() as session:
        assert session.get(LanguageDecision, "domain:test").updated_at == stamp


def test_no_match_is_terminal_without_fabricating_language(tmp_path, monkeypatch):
    _, service = setup_job(tmp_path)
    with service.db.session() as session:
        for provider, payload in (
            ("musicbrainz", {"matched": False}),
            ("lrclib", {"matched": False, "query_version": LRCLIB_QUERY_VERSION}),
        ):
            session.add(
                Evidence(track_uri="domain:test", provider=provider, payload=payload)
            )
    monkeypatch.setattr(
        service.enricher,
        "lrclib",
        lambda *a, **k: pytest.fail("do not repeat completed search"),
    )
    LanguageWorkflow(service, service.running_job).run()
    with service.db.session() as session:
        assert session.get(Track, "domain:test").language == "und"
        assert session.get(LanguageDecision, "domain:test").state == "pending"
        assert not pending_work(session)
    LanguageWorkflow(service, service.running_job).run()
    with service.db.session() as session:
        assert (
            session.scalar(
                select(SourceAttempt).where(SourceAttempt.provider == "lrclib")
            )
            is None
        )
    monkeypatch.setattr(
        "app.language_detection.LANGUAGE_ANALYSIS_VERSION", "future-analysis"
    )
    with service.db.session() as session:
        assert len(pending_work(session)) == 1


def test_independent_services_run_in_parallel_and_wikidata_is_batched(
    tmp_path, monkeypatch
):
    _, service = setup_job(tmp_path)
    barrier = threading.Barrier(2)

    def mb(track):
        barrier.wait(timeout=5)
        return {"matched": True, "recording_id": RECORDING}, "https://musicbrainz.org"

    def metadata(track, cached):
        return {
            **cached,
            "language_metadata_version": METADATA_LANGUAGE_VERSION,
            "language_metadata_work_ids": [WORK],
        }, "https://musicbrainz.org"

    def lyrics(track, **kwargs):
        barrier.wait(timeout=5)
        return {
            "matched": False,
            "query_version": LRCLIB_QUERY_VERSION,
        }, "https://lrclib.net"

    batches = []

    def wikidata(keys):
        batches.append(keys)
        return {key: [{"language": "en", "entity": "Q1"}] for key in keys}

    monkeypatch.setattr(service.enricher, "musicbrainz", mb)
    monkeypatch.setattr(service.enricher, "musicbrainz_language", metadata)
    monkeypatch.setattr(service.enricher, "lrclib", lyrics)
    monkeypatch.setattr(service.enricher, "wikidata_many", wikidata)
    LanguageWorkflow(service, service.running_job).run()
    assert len(batches) == 1 and set(batches[0]) == {
        ("recording", RECORDING),
        ("work", WORK),
    }
    with service.db.session() as session:
        assert session.get(Track, "domain:test").language == "en"
        assert "Wikidata" in session.get(LanguageDecision, "domain:test").origin


def test_errors_are_retryable_and_do_not_erase_success(tmp_path, monkeypatch):
    _, service = setup_job(tmp_path)
    with service.db.session() as session:
        session.add(
            Evidence(
                track_uri="domain:test",
                provider="musicbrainz",
                payload={"matched": False},
            )
        )

    def fail(*a, **k):
        raise SourceError("unavailable", "Temporary failure")

    monkeypatch.setattr(service.enricher, "lrclib", fail)
    LanguageWorkflow(service, service.running_job).run()
    with service.db.session() as session:
        assert len(pending_work(session)) == 1
        assert session.get(LanguageDecision, "domain:test").completed_version == ""
    monkeypatch.setattr(
        service.enricher,
        "lrclib",
        lambda *a, **k: (
            {"matched": False, "query_version": LRCLIB_QUERY_VERSION},
            "https://lrclib.net",
        ),
    )
    LanguageWorkflow(service, service.running_job).run()
    with service.db.session() as session:
        assert not pending_work(session)


def test_manual_language_does_not_modify_genre_or_dates(tmp_path):
    _, service = setup_job(tmp_path)
    with service.db.session() as session:
        track = session.get(Track, "domain:test")
        expected = (
            track.genre_id,
            track.status,
            track.classified_at,
            track.manual_date,
        )
    service.set_languages(["domain:test"], "pt-BR")
    with service.db.session() as session:
        track = session.get(Track, "domain:test")
        assert track.language == track.manual_language == "pt-BR"
        assert (
            track.genre_id,
            track.status,
            track.classified_at,
            track.manual_date,
        ) == expected
        assert session.get(LanguageDecision, track.uri).state == "manual"
        classify_saved(session, select(Track), seal=True)
        assert track.language == "pt-BR"


def test_wikidata_queries_reject_names_invalid_ids_and_injection():
    query = language_query([("recording", RECORDING), ("work", WORK)])
    assert "P4404" in query and "P435" in query and "P407" in query
    for keys in (
        [("artist", RECORDING)],
        [("work", "Name")],
        [("recording", RECORDING + '") }')],
    ):
        with pytest.raises(ValueError):
            language_query(keys)
    with pytest.raises(SourceError):
        parse_languages({"results": {"bindings": [{}]}}, [("recording", RECORDING)])


def test_translated_instrumental_partial_or_multiple_works_are_not_reused():
    track = Track(uri="domain:test", title="Domain", artists=[])
    for attributes in (["translated"], ["partial"], ["instrumental"], ["medley"]):
        payload = work_language_payload(
            {
                "relations": [
                    {
                        "type": "performance",
                        "attributes": attributes,
                        "work": {"id": WORK, "languages": ["eng"]},
                    }
                ]
            }
        )
        evidence = Evidence(
            provider="musicbrainz",
            payload={"matched": True, "recording_id": RECORDING, **payload},
            error="",
        )
        assert lookup_keys(track, evidence) == [("recording", RECORDING)]
    assert language_payload(
        [("work", WORK)],
        {
            ("work", WORK): [
                {"language": "en", "entity": "Q1"},
                {"language": "es", "entity": "Q1"},
            ]
        },
    )["conflict"]


def test_strict_detector_abstains_on_short_or_repetitive_text():
    assert (
        analyze_lyrics("The morning light is shining through the window today")[
            "language"
        ]
        == "und"
    )
    assert analyze_lyrics("la " * 200)["language"] == "und"


def test_old_mixed_lyrics_are_reanalyzed_before_personal_country_rule(tmp_path):
    _, service = setup_job(tmp_path)
    with service.db.session() as session:
        track = session.get(Track, "domain:test")
        sources = [
            Evidence(
                provider="lrclib",
                error="",
                payload={
                    "matched": True,
                    "language": "mul",
                    "language_analysis_version": "lyrics-2",
                },
            ),
            Evidence(
                provider="lastfm",
                error="",
                payload={"matched": True, "scope": "recording", "tags": ["brazilian"]},
            ),
        ]
        assert resolve_language(track, sources, strict=True).language == "mul"
        sources[0].payload = {
            "matched": True,
            "language": "mul",
            "language_analysis_version": LANGUAGE_ANALYSIS_VERSION,
        }
        assert resolve_language(track, sources, strict=True).language == "mul"


def test_source_conflict_cannot_be_overridden_by_another_language_or_tag(tmp_path):
    _, service = setup_job(tmp_path)
    with service.db.session() as session:
        track = session.get(Track, "domain:test")
        sources = [
            Evidence(
                provider="wikidata",
                error="",
                payload={"matched": True, "conflict": True},
            ),
            Evidence(
                provider="lastfm",
                error="",
                payload={
                    "matched": True,
                    "scope": "recording",
                    "tags": ["english", "brazilian"],
                },
            ),
        ]
        result = resolve_language(track, sources, strict=True)
        assert result.conflict and result.language == "und"


def test_stop_and_resume_preserve_completed_queries(tmp_path, monkeypatch):
    _, service = setup_job(tmp_path)
    with service.db.session() as session:
        session.add(
            Evidence(
                track_uri="domain:test",
                provider="musicbrainz",
                payload={"matched": False},
            )
        )
    calls = []

    def lyrics(track, **kwargs):
        calls.append(track.uri)
        service.cancel_event.set()
        return {
            "matched": False,
            "query_version": LRCLIB_QUERY_VERSION,
        }, "https://lrclib.net"

    monkeypatch.setattr(service.enricher, "lrclib", lyrics)
    with pytest.raises(OperationStopped):
        LanguageWorkflow(service, service.running_job).run()
    with service.db.session() as session:
        assert not get_setting(session, "language_workflow_report")["finished"]
    service.cancel_event.clear()
    LanguageWorkflow(service, service.running_job).run()
    assert calls == ["domain:test"]
    with service.db.session() as session:
        assert not pending_work(session)


def test_album_or_artist_language_does_not_define_recording(tmp_path):
    _, service = setup_job(tmp_path)
    with service.db.session() as session:
        track = session.get(Track, "domain:test")
        for scope in ("release", "artist"):
            evidence = Evidence(
                provider="discogs",
                payload={"matched": True, "scope": scope, "language": "en"},
                error="",
            )
            apply_language(session, track, [evidence], strict=True)
            assert track.language == "und"


def test_schema_migration_preserves_existing_labels_and_creates_backup(tmp_path):
    db = Database(tmp_path)
    with db.session() as session:
        session.add(Track(uri="domain:legacy", title="Domain", language="en"))
        set_setting(session, "schema_version", {"number": 3})
    with db.engine.begin() as connection:
        LanguageDecision.__table__.drop(connection)
    db.engine.dispose()
    migrated = Database(tmp_path)
    with migrated.session() as session:
        assert session.get(Track, "domain:legacy").language == "en"
        assert session.get(LanguageDecision, "domain:legacy").state == "preserved"
        assert get_setting(session, "schema_version")["number"] == 4
    assert list((tmp_path / "backups").glob("*.sqlite3"))
