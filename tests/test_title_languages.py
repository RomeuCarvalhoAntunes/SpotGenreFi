"""Regra opt-in, posterior às fontes e separada das confirmações por evidência."""

import re

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.config import Settings
from app.evidence import save_result
from app.jobs import OperationStopped
from app.language_llm_client import LLM_VERSION
from app.language_llm_sources import VERIFIER_VERSION
from app.language_web import WEB_LOOKUP_VERSION, candidate_url
from app.language_resolution import resolve_language
from app.main import create_app
from app.models import Evidence, LanguageDecision, Track
from app.providers import LRCLIB_QUERY_VERSION
from app.title_language import infer_title, title_candidates, apply_title_fallback
from app.track_data import recording_key
from app.wikidata_direct import DIRECT_VERSION, direct_keys, keys_hash
from tests.test_collection_workflow import wait_for_job


def seed(service, count=1):
    with service.db.session() as session:
        for i in range(count):
            track = Track(
                uri="spotify:track:" + str(i).zfill(22),
                title="Hoje eu quero ficar com você",
                artists=[{"name": "Example"}],
            )
            session.add(track)
            session.flush()
            payloads = {
                "lrclib": {"query_version": LRCLIB_QUERY_VERSION},
                "lastfm": {},
                "musicbrainz": {},
                "codex_language": {
                    "llm_version": LLM_VERSION,
                    "verifier_version": VERIFIER_VERSION,
                },
                "vagalume_language": {
                    "web_lookup_version": WEB_LOOKUP_VERSION,
                    "verifier_version": VERIFIER_VERSION,
                    "query_url": candidate_url(track),
                },
                "wikidata_direct": {
                    "wikidata_direct_version": DIRECT_VERSION,
                    "wikidata_keys_hash": keys_hash(direct_keys(track)),
                },
            }
            for name, data in payloads.items():
                save_result(
                    session,
                    track.uri,
                    name,
                    "no_match",
                    {
                        **data,
                        "matched": False,
                        "_schema": 2,
                        "_identity": recording_key(track),
                    },
                    "",
                )


def test_title_detection_is_repeatable_and_conservative():
    assert infer_title("Hoje eu quero ficar com você (Ao Vivo)")["language"] == "pt-BR"
    assert infer_title("This Is Our Home")["language"] == "en"
    for title in (
        "33",
        "Love",
        "Maria",
        "Amor",
        "Corazón de mi vida",
        "Today is bright (Instrumental)",
    ):
        assert not infer_title(title)["matched"]
    assert infer_title("This Is Our Home") == infer_title("This Is Our Home")


def test_final_rule_opt_in_and_counts_preserve_catalogue(tmp_path):
    service = create_app(Settings(tmp_path)).state.service
    seed(service, 2)
    with service.db.session() as session:
        _, summary = title_candidates(session)
        assert summary["ready"] == summary["potential"] == 2
    job = service.start("classify", providers=["lastfm"], collect_only=True)
    wait_for_job(service, job)
    with service.db.session() as session:
        assert all(t.language == "und" for t in session.scalars(select(Track)))
    job = service.start(
        "classify",
        providers=["lastfm"],
        collect_only=True,
        title_fallback=True,
        title_fallback_limit=1,
    )
    wait_for_job(service, job)
    assert service.execution["title_fallback_report"]["applied"] == 1
    with service.db.session() as session:
        tracks = list(session.scalars(select(Track).order_by(Track.uri)))
        assert [t.language for t in tracks] == ["pt-BR", "und"]
        assert all(t.genre_id is None and t.status == "pending" for t in tracks)
        decision = session.get(LanguageDecision, tracks[0].uri)
        assert decision.state == "personal" and "título" in decision.origin
        source = session.scalar(
            select(Evidence).where(Evidence.provider == "title_language")
        )
        assert (
            source.payload["inferred"]
            and source.payload["method"] == "title_text_inference"
        )
        strong = Evidence(
            provider="lrclib",
            payload={
                "matched": True,
                "language": "en",
                "language_analysis_version": "lyrics-3",
            },
        )
        assert (
            resolve_language(tracks[0], [source, strong], strict=True).language == "en"
        )
    # Known languages and completed sources remain stable on repeated runs.
    job = service.start(
        "classify",
        providers=["lastfm"],
        collect_only=True,
        title_fallback=True,
        title_fallback_limit=0,
    )
    wait_for_job(service, job)
    assert service.execution["title_fallback_report"]["applied"] == 0


def test_only_missing_and_conflicting_sources_block_title_rule(tmp_path):
    service = create_app(Settings(tmp_path)).state.service
    seed(service, 3)
    with service.db.session() as session:
        sources = list(
            session.scalars(
                select(Evidence)
                .where(Evidence.provider == "codex_language")
                .order_by(Evidence.track_uri)
            )
        )
        session.delete(sources[0])
        sources[1].error = "quota interrupted"
        sources[2].payload = {
            **sources[2].payload,
            "matched": True,
            "conflict": True,
            "llm_evidence_checked": True,
        }
        session.flush()
        candidates, summary = title_candidates(session)
        assert len(candidates) == 1 and summary["waiting_sources"] == 2
        assert summary["error_ready"] == 1
        assert candidates[0][1]["after_source_error"] is True


def test_selected_scope_local_manual_and_cancellation(tmp_path):
    service = create_app(Settings(tmp_path)).state.service
    seed(service, 3)
    with service.db.session() as session:
        tracks = list(session.scalars(select(Track).order_by(Track.uri)))
        tracks[0].local = True
        tracks[1].manual_language = "es"
        session.flush()
        assert not title_candidates(session, {"uris": [tracks[0].uri, tracks[1].uri]})[
            0
        ]
        assert len(title_candidates(session, {"uris": [tracks[2].uri]})[0]) == 1
    service.cancel_event.set()
    import pytest

    with pytest.raises(OperationStopped):
        apply_title_fallback(service, "unused")


def test_ui_explains_stages_and_title_checkbox_is_unchecked(tmp_path):
    app = create_app(Settings(tmp_path))
    seed(app.state.service)
    with TestClient(app) as client:
        page = client.get("/analysis").text
        field = re.search(r'<input[^>]*name="title_fallback"[^>]*>', page)[0]
        assert "checked" not in field
        assert 'name="title_fallback_limit" value="1"' in page
        assert 'aria-label="Orientações desta etapa"' in page
        assert "não confirmação pela letra" in page


def test_interrupted_collection_never_runs_final_rule(tmp_path, monkeypatch):
    from app.analysis import Analyzer

    service = create_app(Settings(tmp_path)).state.service
    seed(service)

    def stop(_):
        raise OperationStopped()

    monkeypatch.setattr(Analyzer, "run", stop)
    job = service.start(
        "classify", providers=["lastfm"], collect_only=True, title_fallback=True
    )
    import time

    deadline = time.monotonic() + 5
    while service.work_lock.locked() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert not service.work_lock.locked()
    with service.db.session() as session:
        from app.models import Job

        assert session.get(Job, job).state == "stopped"
        assert not list(
            session.scalars(
                select(Evidence).where(Evidence.provider == "title_language")
            )
        )
        assert session.scalar(select(Track.language)) == "und"


def test_error_fallback_runs_before_next_track_and_respects_session_limit(
    tmp_path, monkeypatch
):
    from app.language_research import TrackLanguageResearch
    from app.evidence import SourceError
    from app.db import get_setting

    service = create_app(Settings(tmp_path)).state.service
    seed(service, 3)
    with service.db.session() as session:
        uris = list(session.scalars(select(Track.uri).order_by(Track.uri)))
        for source in session.scalars(
            select(Evidence).where(Evidence.provider == "codex_language")
        ):
            session.delete(source)
    visited = []

    def fail(researcher, track, report):
        researcher.metadata = {"requests": 0}
        if visited:
            with service.db.session() as session:
                assert session.get(Track, visited[0]).language == "pt-BR"
        visited.append(track.uri)
        raise SourceError("unavailable", "Source temporarily unavailable")

    monkeypatch.setattr(TrackLanguageResearch, "run", fail)
    job = service.start(
        "classify",
        selection={"uris": uris},
        language_task="llm",
        title_fallback=True,
        title_fallback_limit=1,
    )
    wait_for_job(service, job)
    assert len(visited) == 3
    assert service.execution["title_fallback_report"]["applied"] == 1
    assert service.execution["title_fallback_report"]["applied_after_error"] == 1
    with service.db.session() as session:
        assert sum(t.language == "pt-BR" for t in session.scalars(select(Track))) == 1
        decision = session.get(LanguageDecision, visited[0])
        assert decision.state == "personal" and "após erro" in decision.origin
        source = session.scalar(
            select(Evidence).where(
                Evidence.track_uri == visited[0], Evidence.provider == "codex_language"
            )
        )
        assert source.error
        saved_report = get_setting(session, "language_report:" + job)
        assert saved_report["title_fallback"]["applied_after_error"] == 1


def test_retry_uses_saved_error_without_requesting_service_again(tmp_path, monkeypatch):
    from app.language_research import TrackLanguageResearch

    service = create_app(Settings(tmp_path)).state.service
    seed(service)
    with service.db.session() as session:
        source = session.scalar(
            select(Evidence).where(Evidence.provider == "codex_language")
        )
        source.error = "source returned HTTP 403"

    def forbidden(*args):
        raise AssertionError(
            "A source request must not be repeated after local fallback"
        )

    monkeypatch.setattr(TrackLanguageResearch, "run", forbidden)
    job = service.start("classify", language_task="llm", title_fallback=True)
    wait_for_job(service, job)
    assert service.execution["title_fallback_report"]["applied_after_error"] == 1
    with service.db.session() as session:
        assert session.scalar(select(Track.language)) == "pt-BR"
