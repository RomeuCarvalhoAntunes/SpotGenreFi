"""Fluxo com banco e filas reais; nenhuma chamada a serviços externos."""

import json
import re

from fastapi.testclient import TestClient
import pytest

from app.config import Settings
from app.db import revision
from app.main import create_app
from app.models import Evidence, Track


def seed(app):
    with app.state.db.session() as session:
        session.add_all(
            [
                Track(
                    uri="domain:pending",
                    title="ReviewPending",
                    artists=[{"name": "Credit"}],
                ),
                Track(
                    uri="domain:confirmed",
                    title="ConfirmedChosen",
                    status="confirmed",
                    genre_id="pop-int",
                    language="en",
                ),
                Track(
                    uri="domain:automatic",
                    title="AutomaticFixed",
                    status="automatic",
                    genre_id="rock-int",
                    language="en",
                    classification_revision=revision(session)["taxonomy"],
                ),
            ]
        )


def csrf(page):
    return re.search(r'name="csrf-token" content="([^"]+)"', page.text)[1]


def test_review_and_confirmation_queues_keep_filters_and_context(tmp_path):
    app = create_app(Settings(tmp_path))
    seed(app)
    with TestClient(app) as client:
        review = client.get("/analysis/review")
        assert review.status_code == 200
        assert "ReviewPending" in review.text
        assert (
            "ConfirmedChosen" not in review.text and "AutomaticFixed" not in review.text
        )
        assert 'name="return_to" value="/analysis/review"' in review.text
        confirmation = client.get("/analysis/confirmations")
        assert "ConfirmedChosen" in confirmation.text
        assert "ReviewPending" not in confirmation.text
        assert 'href="/review/portuguese"' in confirmation.text
        all_tracks = client.get("/analysis/review?status=")
        assert all(
            name in all_tracks.text
            for name in ["ReviewPending", "ConfirmedChosen", "AutomaticFixed"]
        )
        classification = client.get("/analysis/classification")
        assert all(
            name in classification.text
            for name in ["ReviewPending", "ConfirmedChosen", "AutomaticFixed"]
        )


@pytest.mark.parametrize(
    "path,section",
    [
        ("/library", "/analysis"),
        ("/languages", "/analysis"),
        ("/tag-mappings", "/analysis"),
        ("/enrichment", "/analysis"),
        ("/calibration", "/analysis"),
        ("/genres", "/playlists"),
        ("/genres/pop-int", "/playlists"),
        ("/cleanup", "/playlists"),
    ],
)
def test_grouped_navigation_keeps_tools_reachable_and_one_sidebar_selection(
    tmp_path, path, section
):
    app = create_app(Settings(tmp_path))
    with TestClient(app) as client:
        page = client.get(path)
        assert page.status_code == 200
        sidebar = re.search(
            r'<nav aria-label="Navegação principal">(.*?)</nav>', page.text, re.S
        )[1]
        assert len(re.findall(r"<a\s", sidebar)) == 4
        assert re.findall(r'<a href="([^"]+)"\s+aria-current="page"', sidebar) == [
            section
        ]
        if section == "/analysis":
            steps = re.search(
                r'aria-label="Etapas da análise"(.*?)</nav>', page.text, re.S
            )[1]
            assert all(
                f'href="{url}"' in steps
                for url in [
                    "/library",
                    "/analysis",
                    "/languages",
                    "/calibration",
                    "/analysis/classification",
                    "/analysis/review",
                ]
            )
            tools = re.search(
                r'aria-label="Apoio à análise"(.*?)</nav>', page.text, re.S
            )[1]
            assert all(
                f'href="{url}"' in tools
                for url in ["/enrichment", "/tag-mappings", "/analysis/confirmations"]
            )
        else:
            tabs = re.search(
                r'aria-label="Organização das playlists"(.*?)</nav>', page.text, re.S
            )[1]
            assert all(
                f'href="{url}"' in tabs for url in ["/playlists", "/genres", "/cleanup"]
            )


def test_selected_classification_stays_in_its_tab_and_only_changes_selection(tmp_path):
    app = create_app(Settings(tmp_path))
    with app.state.db.session() as session:
        for key in ["selected", "untouched"]:
            track = Track(
                uri="domain:" + key,
                title=key,
                manual_language="en",
                artists=[{"name": "Credit"}],
            )
            session.add(track)
            session.flush()
            session.add(
                Evidence(
                    track_uri=track.uri,
                    provider="lastfm",
                    payload={"matched": True, "scope": "recording", "tags": ["pop"]},
                )
            )
    with TestClient(app) as client:
        page = client.get("/analysis/classification")
        response = client.post(
            "/catalog/classify-cached",
            data={
                "csrf": csrf(page),
                "scope": "selected_tracks",
                "uris": ["domain:selected"],
                "return_to": "/analysis/classification",
                "filters": json.dumps({"status": ""}),
            },
            follow_redirects=False,
        )
        assert response.status_code == 303
        assert response.headers["location"].startswith("/analysis/classification?")
    with app.state.db.session() as session:
        assert session.get(Track, "domain:selected").status == "automatic"
        assert session.get(Track, "domain:untouched").status == "pending"


def test_portuguese_confirmation_changes_only_language_before_classification(tmp_path):
    app = create_app(Settings(tmp_path))
    with app.state.db.session() as session:
        session.add(
            Track(
                uri="domain:pt",
                title="Portuguese",
                language="pt",
                genre_id="mpb",
                status="suggested",
                reason="Keep review",
                suggestions=["mpb", "pop-br"],
                manual_date="2000",
            )
        )
    with TestClient(app) as client:
        page = client.get("/review/portuguese")
        response = client.post(
            "/review/portuguese/preview",
            data={"csrf": csrf(page), "all": "1"},
            follow_redirects=False,
        )
        preview = response.headers["location"].rsplit("/", 1)[-1]
        result = client.post(
            "/review/portuguese/confirm/" + preview, data={"csrf": csrf(page)}
        )
        assert result.status_code == 200
    with app.state.db.session() as session:
        track = session.get(Track, "domain:pt")
        assert (track.language, track.manual_language) == ("pt-BR", "pt-BR")
        assert (track.genre_id, track.status, track.reason, track.manual_date) == (
            "mpb",
            "suggested",
            "Keep review",
            "2000",
        )
        assert track.suggestions == ["mpb", "pop-br"]
        assert track.classified_at is None
