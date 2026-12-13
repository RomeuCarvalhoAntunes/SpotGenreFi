"""Compatibilidade da renomeação usando processos e persistência reais."""

import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

from app.config import Settings
from app.main import create_app
from app.spotify import managed_markers


def configuration_in_process(values):
    environment = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("GENREFI_", "SPOTGENREFI_"))
    }
    environment.update(values)
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            """
import json
from pathlib import Path
from app.config import Settings, app_env
from app.__main__ import local_port
settings = Settings(Path('unused'), redirect_uri='http://127.0.0.1:5173/api/auth/callback')
print(json.dumps({'directory': app_env('DATA_DIR', 'data'), 'port': local_port(settings)}))
""",
        ],
        cwd=Path(__file__).resolve().parents[1],
        env=environment,
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(result.stdout)


def test_old_configuration_still_works_and_new_names_take_priority():
    assert configuration_in_process(
        {"SPOTGENREFI_DATA_DIR": "existing-catalog", "SPOTGENREFI_PORT": "5173"}
    ) == {"directory": "existing-catalog", "port": 5173}
    assert configuration_in_process(
        {
            "SPOTGENREFI_DATA_DIR": "old-catalog",
            "SPOTGENREFI_PORT": "8000",
            "GENREFI_DATA_DIR": "current-catalog",
            "GENREFI_PORT": "5173",
        }
    ) == {"directory": "current-catalog", "port": 5173}
    assert configuration_in_process({}) == {"directory": "data", "port": 5173}


def test_playlist_recovery_recognizes_old_and_new_identifiers(tmp_path):
    app = create_app(Settings(tmp_path))
    assert app.title == "GenreFi"
    with app.state.db.session() as session:
        marker = app.state.service.marker(session, SimpleNamespace(id=7))
    assert marker.startswith("[GenreFi:")
    old = marker.replace("[GenreFi:", "[SpotGenreFi:", 1)
    assert managed_markers(marker) == (marker, old)
    assert managed_markers(old) == (marker, old)
    assert managed_markers("[Other:7]") == ("[Other:7]",)
    app.state.db.engine.dispose()
