import re
from fastapi.testclient import TestClient
from sqlalchemy import select
from app.config import Settings
from app.main import create_app
from app.models import SourceAttempt, Track
from app.catalog import catalog_query
from app.db import revision
from tests.test_language_queue import seed


def test_catalogued_link_includes_manual_decisions_and_excludes_outdated_ones(tmp_path):
    app = create_app(Settings(tmp_path))
    with app.state.db.session() as session:
        version = revision(session)["taxonomy"]
        session.add_all(
            [
                Track(
                    uri="domain:auto",
                    title="Current",
                    genre_id="pop-int",
                    status="automatic",
                    classification_revision=version,
                ),
                Track(
                    uri="domain:manual",
                    title="Manual",
                    genre_id="pop-int",
                    status="confirmed",
                ),
                Track(
                    uri="domain:old",
                    title="Old",
                    genre_id="pop-int",
                    status="automatic",
                    classification_revision=version - 1,
                ),
                Track(uri="domain:pending", title="Pending"),
            ]
        )
    with app.state.db.session() as session:
        assert {
            t.uri for t in session.scalars(catalog_query(session, status="ready"))
        } == {"domain:auto", "domain:manual"}


def test_home_is_compact_and_statistics_are_a_tab(tmp_path):
    app = create_app(Settings(tmp_path))
    seed(app)
    with TestClient(app) as client:
        page = client.get("/")
        assert page.status_code == 200 and "Resolver idiomas" in page.text
        assert page.text.count('class="metric"') == 4
        assert (
            'id="genre-ranking"' not in page.text
            and 'id="language-chart"' not in page.text
        )
        stats = client.get("/?tab=statistics")
        assert (
            stats.status_code == 200
            and 'id="genre-ranking"' in stats.text
            and 'id="language-chart"' in stats.text
        )
        assert 'id="next-step-title"' not in stats.text
        assert 'href="/insights"' not in stats.text
        assert (
            client.get("/insights", follow_redirects=False).headers["location"]
            == "/?tab=statistics"
        )
        assert client.get("/?tab=bad").status_code == 400
        csrf = re.search(r'name="csrf-token" content="([^"]+)"', page.text)[1]
        response = client.post(
            "/catalog/classify-cached",
            data={"csrf": csrf, "return_to": "/"},
            follow_redirects=False,
        )
        assert response.status_code == 303 and response.headers["location"].startswith(
            "/?message="
        )
    with app.state.db.session() as session:
        assert session.scalar(select(SourceAttempt)) is None
