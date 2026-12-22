"""Conexão ChatGPT oficial por stdio; credenciais exclusivas da aplicação."""

import json
import os
import queue
import shutil
import subprocess
import threading
import time

from app.evidence import SourceError


def worker_environment(home):
    # Nunca herdar chaves Spotify, OpenAI API, MCP ou a sessão do aplicativo desktop.
    env = {
        k: os.environ[k]
        for k in ("PATH", "HOME", "LANG", "SSL_CERT_FILE", "SSL_CERT_DIR")
        if k in os.environ
    }
    env.update(CODEX_HOME=str(home), RUST_LOG="off")
    return env


def codex_executable(settings):
    value = shutil.which(settings.codex_binary)
    if not value:
        raise SourceError(
            "configuration",
            "Codex não instalado. Configure GENREFI_CODEX_BINARY ou use a imagem Docker atualizada.",
        )
    return value


class CodexAccount:
    """Mantém somente o transporte e a autorização pendente na memória."""

    def __init__(self, settings):
        self.settings = settings
        self.home = (settings.data_dir / "codex-account").resolve()
        self.lock = threading.RLock()
        self.start_lock = threading.RLock()
        self.auth_lock = threading.Lock()
        self.pending = {}
        self.sequence = 0
        self.process = None
        self.login = None
        self.login_error = ""

    def prepare(self):
        self.home.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.home.chmod(0o700)
        # Não carregar configurações, agentes, ferramentas ou chaves do usuário.
        config = self.home / "config.toml"
        config.write_text(
            'forced_login_method = "chatgpt"\ncli_auth_credentials_store = "file"\nproject_doc_max_bytes = 0\n[analytics]\nenabled = false\n[features]\nplugins = false\n[plugins._default]\nenabled = false\n[skills]\ninclude_instructions = false\n[skills.bundled]\nenabled = false\n[cloud.skills]\nenabled = false\n',
            encoding="utf-8",
        )
        config.chmod(0o600)

    def _send(self, message):
        try:
            self.process.stdin.write(json.dumps(message) + "\n")
            self.process.stdin.flush()
        except (OSError, AttributeError) as error:
            raise SourceError(
                "unavailable", "A conexão local com o Codex foi interrompida."
            ) from error

    def _read(self, process):
        try:
            for line in process.stdout:
                if len(line) > 1_000_000:
                    break
                try:
                    data = json.loads(line)
                except ValueError:
                    continue
                with self.lock:
                    response = self.pending.get(data.get("id"))
                    if response:
                        response.put(data)
                    elif data.get("method") == "account/login/completed":
                        params = data.get("params", {})
                        if self.login and params.get("loginId") == self.login.get(
                            "loginId"
                        ):
                            self.login = None
                            self.login_error = (
                                ""
                                if params.get("success")
                                else "Autorização não concluída. Tente conectar novamente."
                            )
                    elif "id" in data and "method" in data:
                        # Este transporte só atende autenticação; nunca aprova ferramentas.
                        self._send(
                            {
                                "id": data["id"],
                                "error": {
                                    "code": -32601,
                                    "message": "Unsupported request",
                                },
                            }
                        )
        finally:
            with self.lock:
                for response in self.pending.values():
                    response.put({"error": {"message": "transport_closed"}})

    def _start(self):
        with self.start_lock:
            if self.process and self.process.poll() is None:
                return
            self.prepare()
            self.process = subprocess.Popen(
                [codex_executable(self.settings), "app-server", "--listen", "stdio://"],
                cwd=self.home,
                env=worker_environment(self.home),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                bufsize=1,
            )
            threading.Thread(
                target=self._read, args=(self.process,), daemon=True
            ).start()
            try:
                self.rpc(
                    "initialize",
                    {
                        "clientInfo": {
                            "name": "genrefi",
                            "title": "GenreFi",
                            "version": "1.0",
                        }
                    },
                    start=False,
                )
                with self.lock:
                    self._send({"method": "initialized", "params": {}})
            except Exception:
                self.close()
                raise

    def rpc(self, method, params=None, *, start=True):
        if start:
            self._start()
        response = queue.Queue()
        with self.lock:
            self.sequence += 1
            identity = self.sequence
            self.pending[identity] = response
            self._send({"id": identity, "method": method, "params": params or {}})
        try:
            data = response.get(timeout=25)
            if "error" in data:
                # Erros externos podem conter dados de conta: não propagá-los.
                raise SourceError(
                    "unavailable",
                    "O Codex não concluiu esta solicitação. Confira a conexão e tente novamente.",
                )
            return data.get("result", {})
        except queue.Empty as error:
            raise SourceError(
                "unavailable", "O Codex demorou a responder. Tente novamente."
            ) from error
        finally:
            with self.lock:
                self.pending.pop(identity, None)

    def status(self):
        try:
            account = (
                self.rpc("account/read", {"refreshToken": False}).get("account") or {}
            )
            connected = account.get("type") == "chatgpt"
            with self.lock:
                if connected:
                    self.login = None
                if self.login and time.monotonic() >= self.login["expires"]:
                    self.login = None
                    self.login_error = "O código expirou. Inicie uma nova conexão."
                login = (
                    {k: self.login[k] for k in ("verificationUrl", "userCode")}
                    if self.login
                    else None
                )
            return {
                "available": True,
                "connected": connected,
                "plan": account.get("planType", "") if connected else "",
                "login": login,
                "error": self.login_error,
            }
        except SourceError as error:
            return {
                "available": False,
                "connected": False,
                "login": None,
                "error": str(error),
            }

    def connect(self):
        with self.auth_lock:
            return self._connect()

    def _connect(self):
        state = self.status()
        if not state["available"]:
            raise SourceError("configuration", state["error"])
        if state["connected"] or state["login"]:
            return state
        result = self.rpc("account/login/start", {"type": "chatgptDeviceCode"})
        # Nunca redirecionar o usuário a um endereço fornecido pelo modelo.
        if (
            result.get("verificationUrl") != "https://auth.openai.com/codex/device"
            or not isinstance(result.get("userCode"), str)
            or not result.get("loginId")
        ):
            raise SourceError(
                "invalid_response", "O Codex não forneceu uma autorização compatível."
            )
        with self.lock:
            self.login_error = ""
            self.login = {**result, "expires": time.monotonic() + 900}
        return self.status()

    def disconnect(self):
        with self.auth_lock:
            if self.login:
                self.rpc("account/login/cancel", {"loginId": self.login["loginId"]})
            self.rpc("account/logout")
            self.login = None
            self.login_error = ""

    def models(self):
        if not self.status()["connected"]:
            return []
        data = self.rpc("model/list", {"includeHidden": False})
        return [
            {
                "id": m["id"],
                "name": m.get("displayName", m["id"]),
                "default": bool(m.get("isDefault")),
                "efforts": [
                    x["reasoningEffort"] for x in m.get("supportedReasoningEfforts", [])
                ],
                "default_effort": m.get("defaultReasoningEffort", "medium"),
            }
            for m in data.get("data", [])
            if isinstance(m, dict) and isinstance(m.get("id"), str)
        ]

    def check_quota(self):
        data = self.rpc("account/rateLimits/read")
        limits = list((data.get("rateLimitsByLimitId") or {}).values()) or [
            data.get("rateLimits") or {}
        ]
        if any(
            (limit.get(window) or {}).get("usedPercent", 0) >= 100
            for limit in limits
            for window in ("primary", "secondary")
        ):
            raise SourceError(
                "rate_limit",
                "Cota do ChatGPT atingida. Aguarde a renovação; nenhum crédito será comprado pela aplicação.",
            )

    def close(self):
        process = self.process
        self.process = None
        if process and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=3)
        if process:
            if process.stdin:
                process.stdin.close()
            if process.stdout:
                process.stdout.close()
