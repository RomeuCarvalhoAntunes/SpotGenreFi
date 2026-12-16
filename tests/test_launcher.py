import socket
from pathlib import Path
from urllib.request import urlopen

from app.config import Settings
from app.launcher import LocalServer


def test_background_server_starts_once_and_stops_without_remote_services(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("LASTFM_BROWSER_HEADLESS", "true")
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    settings = Settings(
        tmp_path / "catalog",
        redirect_uri=f"http://127.0.0.1:{port}/api/auth/callback",
        lastfm_mode="web",
        lastfm_browser_headless=False,
    )
    server = LocalServer(runtime_dir=tmp_path / "runtime")
    state = None
    try:
        state = server.start(settings, port)
        assert server._health(state)
        assert server.process.pid == state["pid"]
        assert server.start(settings, port)["pid"] == state["pid"]
        assert Path(settings.data_dir / "catalog.sqlite3").is_file()
        with urlopen(f"http://127.0.0.1:{port}/settings", timeout=5) as response:
            assert "Navegador com janela" in response.read().decode()
    finally:
        if state:
            server.stop()
    assert not server.state_path.exists()
    assert server.process.poll() is not None
    server.stop()
