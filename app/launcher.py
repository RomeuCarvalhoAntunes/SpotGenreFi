"""Controle do servidor local em segundo plano, com PID e log próprios."""

import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import time
from urllib.request import urlopen
import uuid


class LocalServer:
    def __init__(self, root=None, runtime_dir=None):
        self.root = Path(root or Path(__file__).resolve().parent.parent)
        self.directory = Path(runtime_dir or self.root / ".runtime")
        self.state_path = self.directory / "server.json"
        self.log_path = self.directory / "server.log"
        self.process = None

    def _state(self):
        if not self.state_path.is_file():
            return None
        try:
            state = json.loads(self.state_path.read_text())
            if (
                int(state["pid"]) > 1
                and 1 <= int(state["port"]) <= 65535
                and state["runtime_id"]
            ):
                return state
        except (ValueError, TypeError, KeyError):
            pass
        raise ValueError(
            "O controle do servidor local está inválido. Confira .runtime/server.json."
        )

    @staticmethod
    def _health(state):
        try:
            with urlopen(
                f"http://127.0.0.1:{state['port']}/health", timeout=0.5
            ) as response:
                return json.load(response).get("runtime_id") == state["runtime_id"]
        except (OSError, ValueError):
            return False

    def _owned_process(self, state):
        # Em Linux, confira também o comando antes de sinalizar um PID salvo.
        process = Path(f"/proc/{state['pid']}")
        if sys.platform.startswith("linux"):
            try:
                args = (process / "cmdline").read_bytes().split(b"\0")
                return (
                    args[1:3] == [b"-m", b"app"]
                    and (process / "cwd").resolve() == self.root.resolve()
                )
            except OSError:
                return False
        return self._health(state)

    def start(self, settings, port):
        self.directory.mkdir(parents=True, exist_ok=True)
        self.directory.chmod(0o700)
        previous = self._state()
        if previous and self._owned_process(previous):
            print(f"GenreFi já está em execução: http://127.0.0.1:{previous['port']}")
            return previous
        with socket.socket() as connection:
            connection.settimeout(0.5)
            if connection.connect_ex(("127.0.0.1", port)) == 0:
                raise ValueError(
                    "A porta configurada já está em uso. Encerre a instância anterior antes de iniciar."
                )
        runtime_id = uuid.uuid4().hex
        environment = {
            **os.environ,
            "GENREFI_RUNTIME_ID": runtime_id,
            "GENREFI_PORT": str(port),
            "GENREFI_DATA_DIR": str(settings.data_dir.resolve()),
            "SPOTIFY_CLIENT_ID": settings.spotify_client_id,
            "SPOTIFY_REDIRECT_URI": settings.redirect_uri,
            "LASTFM_API_KEY": settings.lastfm_key,
            "LASTFM_MODE": settings.lastfm_mode,
            "LASTFM_BROWSER_CHANNEL": settings.lastfm_browser_channel,
            "LASTFM_BROWSER_HEADLESS": str(settings.lastfm_browser_headless).lower(),
            "MUSICBRAINZ_CONTACT": settings.contact,
            "DISCOGS_TOKEN": settings.discogs_token,
            "GENIUS_ACCESS_TOKEN": settings.genius_access_token,
            "DISCOGS_WORKERS": str(settings.discogs_workers),
        }
        options = (
            {
                "creationflags": subprocess.DETACHED_PROCESS
                | subprocess.CREATE_NEW_PROCESS_GROUP
            }
            if os.name == "nt"
            else {"start_new_session": True}
        )
        descriptor = os.open(
            self.log_path, os.O_CREAT | os.O_APPEND | os.O_WRONLY, 0o600
        )
        with os.fdopen(descriptor, "ab") as log:
            self.process = subprocess.Popen(
                [sys.executable, "-m", "app"],
                cwd=self.root,
                env=environment,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                **options,
            )
        state = {"pid": self.process.pid, "port": port, "runtime_id": runtime_id}
        descriptor = os.open(
            self.state_path, os.O_CREAT | os.O_TRUNC | os.O_WRONLY, 0o600
        )
        with os.fdopen(descriptor, "w") as file:
            json.dump(state, file)
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                self.state_path.unlink(missing_ok=True)
                raise ValueError(
                    f"A aplicação não iniciou. Consulte o log em {self.log_path}."
                )
            if self._health(state):
                print(f"GenreFi iniciado em segundo plano: http://127.0.0.1:{port}")
                print(f"Log: {self.log_path}")
                return state
            time.sleep(0.1)
        self.stop()
        raise ValueError(
            f"A inicialização excedeu o tempo esperado. Consulte {self.log_path}."
        )

    def stop(self):
        state = self._state()
        if not state:
            print("Nenhum servidor local gerenciado em execução.")
            return
        if not self._owned_process(state):
            self.state_path.unlink(missing_ok=True)
            print("A instância registrada já foi encerrada.")
            return
        os.kill(state["pid"], signal.SIGTERM)
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if self.process and self.process.pid == state["pid"]:
                self.process.poll()
            if not self._owned_process(state):
                if self.process and self.process.pid == state["pid"]:
                    self.process.wait(timeout=5)
                self.state_path.unlink(missing_ok=True)
                print("GenreFi local encerrado.")
                return
            time.sleep(0.1)
        raise ValueError(
            "O servidor ainda está encerrando. Aguarde e execute a parada novamente."
        )
