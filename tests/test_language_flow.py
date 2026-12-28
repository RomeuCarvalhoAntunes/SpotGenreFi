"""Progresso por etapas, evidência Genius e retomada sem repetir a biblioteca."""

import re
from types import SimpleNamespace

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.config import Settings
from app.db import set_setting
from app.genius_validation import text_verified
from app.language_flow import STAGES, language_flow
from app.language_pipeline import LanguagePipeline
from app.language_resolution import resolve_language
from app.main import create_app
from app.models import Evidence, Job, Track
from app.language_detection import LANGUAGE_ANALYSIS_VERSION


def evidence(provider, **payload):
    return SimpleNamespace(
        provider=provider,
        error="",
        payload={"matched": True, "scope": "song", **payload},
    )


def track():
    return SimpleNamespace(
        uri="domain:track",
        title="Example",
        artists=[{"name": "Singer"}],
        duration_ms=0,
        album="",
        isrc="",
        manual_language="",
    )


def proof(code="pt"):
    return dict(
        language=code,
        lyrics_found=True,
        source_text_hash="a" * 64,
        language_analysis_version=LANGUAGE_ANALYSIS_VERSION,
        analyzed_words=80,
        languages={code: 80},
    )


def test_genius_api_is_candidate_even_when_it_declares_a_known_code():
    for code in ["en", "pt", "eu", "zxx"]:
        r = resolve_language(track(), [evidence("genius_language", language=code)])
        assert r.language == "und" and r.candidates == (code,)
    # Regression for the benchmark's metadata contradiction: the text survives.
    r = resolve_language(
        track(),
        [
            evidence("genius_language", language="eu"),
            evidence(
                "lrclib",
                language="pt",
                language_analysis_version=LANGUAGE_ANALYSIS_VERSION,
            ),
        ],
        strict=True,
    )
    assert r.language == "pt" and not r.conflict


def test_genius_requires_sufficient_text_and_keeps_real_conflicts_pending():
    assert text_verified(proof())
    assert not text_verified({**proof(), "analyzed_words": 18})
    assert not text_verified({**proof(), "languages": {"en": 80}})
    assert not text_verified({**proof(), "conflict": True})
    assert (
        resolve_language(
            track(), [evidence("genius_web", **proof())], strict=True
        ).language
        == "pt"
    )
    assert (
        resolve_language(
            track(), [evidence("genius_web", language="en", lyrics_found=False)]
        ).language
        == "und"
    )
    assert resolve_language(
        track(), [evidence("genius_web", **proof(), conflict=True)]
    ).conflict
    assert text_verified(
        {
            "lyrics_found": True,
            "instrumental": True,
            "verification_method": "explicit_instrumental_marker",
        }
    )


def test_completed_search_does_not_claim_all_languages_were_found():
    execution = {
        "language_task": "search",
        "language_search": {"selected": 12, "pending": 5, "finished": True},
        "language_stages": [
            {"key": key, "state": "done", "changed": 0} for key, _ in STAGES
        ],
    }
    flow = language_flow(execution, busy=False)
    assert flow["completed"] == 8 and flow["resolved"] == 7 and flow["pending"] == 5
    assert "ainda há" in flow["result"] and "5 pendentes" in flow["headline"]
    execution["language_stages"][2]["state"] = "running"
    flow = language_flow(execution, busy=False)
    assert flow["current"]["state"] == "interrupted" and flow["completed"] == 7
    assert flow["active"] == []


def test_progress_endpoint_and_language_page_share_the_same_plan(tmp_path):
    app = create_app(Settings(tmp_path))
    service = app.state.service
    with service.db.session() as db:
        db.add(Job(id="flow", kind="classify", state="running"))
    service.running_job = "flow"
    service.work_lock.acquire()
    service.execution = {
        "language_task": "search",
        "language_search": {"selected": 12, "pending": 10, "finished": False},
        "language_stages": [
            {"key": "saved", "state": "done", "changed": 2},
            {"key": "lrclib", "state": "running", "changed": 0},
        ],
        "active": {
            "lrclib:x": {
                "uri": "domain:x",
                "title": "Current song",
                "artists": "Singer",
                "provider": "lrclib",
                "message": "GET LRCLIB",
            }
        },
        "providers": {},
    }
    try:
        with TestClient(app) as client:
            flow = client.get("/api/progress").json()["language_flow"]
            assert (
                flow["current"]["key"] == "lrclib"
                and flow["resolved"] == 2
                and flow["busy"]
            )
            assert flow["active"][0]["title"] == "Current song"
            page = client.get("/languages").text
            assert 'data-language-step="lrclib" data-state="running"' in page
            assert "Current song" in page and "Metadado isolado não confirma" in page
            assert (
                "<summary>Fontes, resultados e ferramentas avançadas</summary>" in page
            )
    finally:
        service.work_lock.release()


def test_resume_search_uses_remaining_tracks_in_previous_selection(
    tmp_path, monkeypatch
):
    app = create_app(Settings(tmp_path))
    service = app.state.service
    with service.db.session() as db:
        db.add_all(
            [
                Track(uri="domain:pending", title="Pending"),
                Track(uri="domain:known", title="Known", language="en"),
                Track(uri="domain:outside", title="Outside"),
            ]
        )
        db.add(Job(id="stopped", kind="classify", state="stopped"))
        set_setting(
            db,
            "job:stopped",
            {
                "language_task": "search",
                "selection": {"uris": ["domain:pending", "domain:known"]},
                "providers": {"lrclib": {}},
            },
        )
    calls = []
    monkeypatch.setattr(service, "start", lambda *a, **kw: calls.append(kw))
    with TestClient(app) as client:
        page = client.get("/analysis").text
        csrf = re.search(r'name="csrf-token" content="([^"]+)"', page)[1]
        r = client.post(
            "/jobs/classify",
            data={"csrf": csrf, "scope": "resume"},
            follow_redirects=False,
        )
        assert r.status_code == 303
    assert calls[0]["selection"] == {"uris": ["domain:pending"]}
    assert calls[0]["language_task"] == "search" and not calls[0]["force"]


def test_metadata_stage_does_not_discover_musicbrainz_identities(tmp_path, monkeypatch):
    service = create_app(Settings(tmp_path)).state.service
    with service.db.session() as db:
        db.add(Track(uri="domain:no-id", title="Example"))
    p = LanguagePipeline(service, "unused")
    p.uris = ["domain:no-id"]
    monkeypatch.setattr(
        p,
        "query",
        lambda *a: (_ for _ in ()).throw(AssertionError("Unnecessary MB discovery")),
    )
    monkeypatch.setattr(p, "wikidata", lambda *a: None)
    monkeypatch.setattr(
        "app.language_direct.DirectLanguageWorkflow.run", lambda *a: None
    )
    p.metadata_stage()


def test_genius_stage_does_not_repeat_failed_api_lookup_in_scraper(
    tmp_path, monkeypatch
):
    service = create_app(
        Settings(tmp_path, genius_access_token="unit-test")
    ).state.service
    with service.db.session() as db:
        db.add(Track(uri="domain:failed", title="Failed"))
    p = LanguagePipeline(service, "unused")
    p.uris = ["domain:failed"]
    monkeypatch.setattr(
        "app.genius_language.lookup_genius_languages",
        lambda *a: {"state": "done", "identified": 0, "failures": 1},
    )
    monkeypatch.setattr(
        "app.analysis.Analyzer.run",
        lambda *a: (_ for _ in ()).throw(
            AssertionError("Duplicate API attempt through scraping")
        ),
    )
    assert p.genius_stage()["state"] == "done"
