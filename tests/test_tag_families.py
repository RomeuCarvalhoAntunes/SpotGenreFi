"""Famílias aprovadas: variantes controladas, idioma e catálogo persistente."""

import re

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import func, select

from app.classifier import classify
from app.config import Settings
from app.db import Database
from app.domain import memberships
from app.main import create_app
from app.models import CatalogDecision, Evidence, Genre, SourceAttempt, Track


def seed(db, tag="metal", language="en", scope="recording", provider="lastfm"):
    with db.session() as session:
        session.add(
            Track(
                uri="domain:metal",
                title="Domain",
                artists=[{"name": "Credit"}],
                manual_language=language,
                language=language,
            )
        )
        session.flush()
        payload = {"matched": True, "tags": [tag]}
        if scope:
            payload["scope"] = scope
        if scope in {"release", "artist"}:
            payload = {
                "matched": True,
                "scope": scope,
                "album_tags" if scope == "release" else "artist_tags": [tag],
            }
        session.add(
            Evidence(track_uri="domain:metal", provider=provider, payload=payload)
        )


def decide(db):
    with db.session() as session:
        track = session.get(Track, "domain:metal")
        evidence = list(session.scalars(select(Evidence)))
        genres = {g.id: g for g in session.scalars(select(Genre))}
        return classify(track, evidence, genres)


@pytest.mark.parametrize(
    "tag",
    [
        "metal",
        "heavy metal",
        "HEAVY-METAL",
        "nu_metal",
        "alternative metal",
        "black metal",
        "speed metal",
        "metal rock",
        "rock/metal",
    ],
)
def test_metal_variants_map_to_existing_rock_genre(tmp_path, tag):
    db = Database(tmp_path)
    seed(db, tag)
    decision = decide(db)
    assert (decision.status, decision.genre_id) == ("automatic", "rock-int")


@pytest.mark.parametrize(
    "language,status,genre",
    [
        ("pt-BR", "automatic", "rock-br"),
        ("en", "automatic", "rock-int"),
        ("und", "suggested", None),
        ("pt", "suggested", None),
        ("mul", "suggested", None),
        ("es", "automatic", "latina"),
        ("zxx", "automatic", "instrumental"),
    ],
)
def test_language_and_approved_priorities_are_preserved(
    tmp_path, language, status, genre
):
    db = Database(tmp_path)
    seed(db, language=language)
    result = decide(db)
    assert (result.status, result.genre_id) == (status, genre)
    if genre == "rock-br":
        with db.session() as session:
            genres = {g.id: g for g in session.scalars(select(Genre))}
            assert memberships(genre, genres) == {"rock-br", "mpb"}


@pytest.mark.parametrize(
    "scope,provider",
    [
        ("artist", "lastfm"),
        ("release", "lastfm"),
        (None, "lastfm"),
        ("recording", "musicbrainz"),
    ],
)
def test_context_unqualified_scopes_and_other_providers_cannot_trigger_family_auto(
    tmp_path, scope, provider
):
    db = Database(tmp_path)
    seed(db, scope=scope, provider=provider)
    assert decide(db).status == "suggested"


@pytest.mark.parametrize("tag", ["metallica", "metal guitar", "not metal", "pop rock"])
def test_partial_matches_do_not_invent_family_membership(tmp_path, tag):
    db = Database(tmp_path)
    seed(db, tag)
    assert decide(db).genre_id is None


def test_specific_personal_category_and_draft_override_take_priority(tmp_path):
    db = Database(tmp_path)
    seed(db, tag="heavy-metal")
    with db.session() as session:
        session.add(
            Genre(
                id="personal-metal",
                name="Metal pessoal",
                languages=["en"],
                aliases=["metal"],
                description="Domain",
                parents=[],
            )
        )
    assert decide(db).genre_id == "personal-metal"
    with db.session() as session:
        track = session.get(Track, "domain:metal")
        evidence = list(session.scalars(select(Evidence)))
        genres = {g.id: g for g in session.scalars(select(Genre))}
        ignored = classify(
            track,
            evidence,
            genres,
            tag_mappings=[
                {
                    "tag": "heavy-metal",
                    "mode": "ignore",
                    "genre_ids": [],
                    "languages": [],
                }
            ],
        )
        assert ignored.genre_id is None


def test_family_cataloguing_is_idempotent_and_does_not_query_sources(tmp_path):
    app = create_app(Settings(tmp_path))
    seed(app.state.db)
    db, service = app.state.db, app.state.service
    service.work_lock.acquire()
    service.running_kind = "classify"
    try:
        with TestClient(app) as client:
            page = client.get("/tag-mappings?state=family")
            assert page.status_code == 200 and "Família Metal" in page.text
            csrf = re.search(r'name="csrf-token" content="([^"]+)"', page.text)[1]
            for _ in range(5):
                response = client.post(
                    "/tag-mappings/catalog-family", data={"csrf": csrf, "tag": "metal"}
                )
                assert (
                    response.status_code == 200
                    and "Família Metal ativa" in response.text
                )
            with db.session() as session:
                track = session.get(Track, "domain:metal")
                assert (track.status, track.genre_id) == ("automatic", "rock-int")
                assert (
                    session.get(CatalogDecision, track.uri).engine_version == "rules-4"
                )
                assert (
                    session.scalar(select(func.count()).select_from(SourceAttempt)) == 0
                )
                session.scalar(select(Evidence)).payload = {
                    "matched": True,
                    "scope": "recording",
                    "tags": ["pop"],
                }
            assert service.classify_cached(seal=True)["changed"] == 0
            service.confirm("domain:metal", "pop-int", "en")
            assert (
                service.classify_cached(seal=True, refresh=True)["confirmed_preserved"]
                == 1
            )
            with db.session() as session:
                assert session.get(Track, "domain:metal").genre_id == "pop-int"
    finally:
        service.running_kind = None
        service.work_lock.release()
