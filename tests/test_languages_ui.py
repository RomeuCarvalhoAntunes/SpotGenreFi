import re

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


def test_language_page_and_run_are_csrf_protected(tmp_path):
    app = create_app(Settings(tmp_path))
    with TestClient(app) as client:
        page = client.get("/languages")
        assert page.status_code == 200 and "Resolver idiomas pendentes" in page.text
        assert client.post("/languages/run").status_code == 403
        token = re.search(r'name="csrf-token" content="([^"]+)"', page.text)[1]
        result = client.post(
            "/languages/run", data={"csrf": token}, follow_redirects=False
        )
        assert result.status_code == 303 and result.headers["location"].startswith(
            "/languages"
        )
