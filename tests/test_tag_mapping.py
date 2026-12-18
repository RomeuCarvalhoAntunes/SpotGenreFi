"""Rascunhos com SQLite real e simulações locais, sem provedores simulados."""

import re

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import func, select

from app.classifier import classify
from app.config import Settings
from app.db import get_setting, revision
from app.main import create_app
from app.models import CatalogDecision, Evidence, Genre, Preview, SourceAttempt, Track
from app.tag_mapping import DRAFT_KEY, inventory, validate_rule


def seed(app):
    db = app.state.db
    with db.session() as session:
        for key, language, scope in [
            ("br", "pt-BR", "recording"),
            ("en", "en", "recording"),
            ("und", "und", "recording"),
            ("album", "pt-BR", "release"),
            ("artist", "pt-BR", "artist"),
            ("manual", "pt-BR", "recording"),
            ("fixed", "pt-BR", "recording"),
            ("legacy", "pt-BR", None),
        ]:
            session.add(
                Track(
                    uri="domain:" + key,
                    title="Domain " + key,
                    artists=[{"name": "Credit"}],
                    language=language,
                    manual_language=language if language != "und" else "",
                    status="confirmed" if key == "manual" else "pending",
                    genre_id="pop-br" if key == "manual" else None,
                )
            )
            session.flush()
            payload = {"matched": True, "tags": ["funk"]}
            if scope:
                payload["scope"] = scope
            if scope in {"release", "artist"}:
                payload = {
                    "matched": True,
                    "scope": scope,
                    "album_tags" if scope == "release" else "artist_tags": ["funk"],
                }
            session.add(
                Evidence(track_uri="domain:" + key, provider="lastfm", payload=payload)
            )
        session.add(
            Evidence(
                track_uri="domain:fixed",
                provider="musicbrainz",
                payload={"matched": True, "tags": ["pop"]},
            )
        )
    app.state.service.classify_cached({"uris": ["domain:fixed"]}, seal=True)


def inputs(session):
    genres = {item.id: item for item in session.scalars(select(Genre))}
    return (
        genres,
        list(session.scalars(select(Track))),
        list(session.scalars(select(Evidence))),
    )


def test_mapping_is_source_and_language_specific_and_preserves_normal_engine(tmp_path):
    app = create_app(Settings(tmp_path))
    seed(app)
    with app.state.db.session() as session:
        genres, tracks, evidence = inputs(session)
        rule = validate_rule(
            {
                "tag": "FÚNK",
                "mode": "automatic",
                "genre_ids": ["funk-br"],
                "languages": ["pt-BR"],
            },
            genres,
        )
        for track in tracks:
            rows = [item for item in evidence if item.track_uri == track.uri]
            baseline = classify(track, rows, genres)
            decision = classify(track, rows, genres, tag_mappings=[rule])
            if track.uri == "domain:br":
                assert baseline.status == "suggested"
                assert (decision.status, decision.genre_id) == ("automatic", "funk-br")
                suggestion = classify(
                    track, rows, genres, tag_mappings=[rule | {"mode": "suggest"}]
                )
                assert (
                    suggestion.status == "suggested"
                    and "funk-br" in suggestion.candidates
                )
            elif track.uri in {
                "domain:album",
                "domain:artist",
                "domain:legacy",
                "domain:en",
                "domain:und",
            }:
                assert decision.status != "automatic"
            assert classify(track, rows, genres) == baseline
        rows = inventory(tracks, evidence, genres, {})
        assert len(rows["funk"]["recording"]) == 5
        assert len(rows["funk"]["release"]) == len(rows["funk"]["artist"]) == 1


@pytest.mark.parametrize(
    "changes",
    [
        {"mode": []},
        {"mode": "automatic", "genre_ids": []},
        {"mode": "automatic", "genre_ids": ["soundtrack"]},
        {"mode": "automatic", "genre_ids": ["instrumental"]},
        {"languages": ["und"]},
        {"languages": ["en"]},
        {"genre_ids": ["missing"]},
        {"tag": ""},
    ],
)
def test_invalid_conditions_are_rejected(tmp_path, changes):
    app = create_app(Settings(tmp_path))
    with app.state.db.session() as session:
        genres = {item.id: item for item in session.scalars(select(Genre))}
        with pytest.raises(ValueError):
            validate_rule(
                {
                    "tag": "funk",
                    "mode": "automatic",
                    "genre_ids": ["funk-br"],
                    "languages": ["pt-BR"],
                }
                | changes,
                genres,
            )


def test_drafts_and_preview_do_not_mutate_catalogue_during_collection(tmp_path):
    app = create_app(Settings(tmp_path))
    seed(app)
    db, service = app.state.db, app.state.service
    with db.session() as session:
        initial_revision = revision(session)
        before = [
            (
                track.uri,
                track.status,
                track.genre_id,
                track.language,
                track.classified_at,
            )
            for track in session.scalars(select(Track).order_by(Track.uri))
        ]
    service.work_lock.acquire()
    service.running_kind = "classify"
    try:
        with TestClient(app) as client:
            page = client.get("/tag-mappings")
            assert page.status_code == 200 and "Tags do Last.fm" in page.text
            assert client.get("/tag-mappings?scope=context").status_code == 200
            detail = client.get("/tag-mappings/details?tag=funk")
            assert detail.status_code == 200 and 'value="pt-BR" checked' in detail.text
            token = re.search(r'name="csrf-token" content="([^"]+)"', page.text)[1]
            form = {
                "csrf": token,
                "tag": "funk",
                "mode": "automatic",
                "genre_ids": "funk-br",
                "languages": "pt-BR",
                "revision": "0",
            }
            saved = client.post("/tag-mappings/save", data=form)
            assert saved.status_code == 200
            assert client.post("/tag-mappings/save", data=form).status_code == 400
            response = client.post(
                "/tag-mappings/preview", data=form, follow_redirects=False
            )
            assert response.status_code == 303
            url = response.headers["location"]
            preview = client.get(url)
            assert (
                preview.status_code == 200
                and preview.text.count('class="track-with-cover"') == 5
            )
            assert (
                "Decisão fixada ou manual preservada" in preview.text
                and "Resultado automático na simulação" in preview.text
            )
            assert (
                client.post(
                    "/execute/" + url.rsplit("/", 1)[-1], data={"csrf": token}
                ).status_code
                == 400
            )
            assert client.get("/tag-mappings?state=draft").status_code == 200
            service.running_kind = "sync"
            assert (
                client.post(
                    "/tag-mappings/save", data=form | {"revision": "1"}
                ).status_code
                == 400
            )
            service.running_kind = "classify"
            assert (
                client.post(
                    "/tag-mappings/discard", data=form | {"revision": "1"}
                ).status_code
                == 200
            )
            assert client.get("/tag-mappings?state=bogus").status_code == 400
            with db.session() as session:
                assert get_setting(session, DRAFT_KEY) == {}
                assert revision(session) == initial_revision
                assert (
                    session.scalar(select(func.count()).select_from(SourceAttempt)) == 0
                )
                assert (
                    session.get(CatalogDecision, "domain:fixed").result["genre_id"]
                    == "pop-br"
                )
                after = [
                    (
                        track.uri,
                        track.status,
                        track.genre_id,
                        track.language,
                        track.classified_at,
                    )
                    for track in session.scalars(select(Track).order_by(Track.uri))
                ]
                assert before == after
                item = session.get(Preview, url.rsplit("/", 1)[-1])
                item.created_at = "2000-01-01T00:00:00+00:00"
            assert client.get(url).status_code == 400
    finally:
        service.running_kind = None
        service.work_lock.release()


def test_empty_account_does_not_show_research_as_library_data(tmp_path):
    app = create_app(Settings(tmp_path))
    with TestClient(app) as client:
        page = client.get("/tag-mappings")
        assert page.status_code == 200 and "Nenhuma tag disponível" in page.text
        assert client.get("/tag-mappings/details?tag=house").status_code == 400
