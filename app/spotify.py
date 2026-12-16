"""OAuth PKCE e transporte Spotify. Leituras e gravações têm entradas distintas."""

import base64
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import threading
import time
from urllib.parse import urlencode, urlparse
from app.jobs import check_stop

import httpx


class RemoteError(ValueError):
    pass


class SpotifyHTTPError(RemoteError):
    def __init__(self, status_code):
        self.status_code = status_code
        super().__init__(
            f"Spotify respondeu {status_code}. Confira permissões e conexão para retomar."
        )


class RateLimited(RemoteError):
    pass


def same_account(stored, current):
    if stored.get("account_id") and current.get("account_id"):
        return stored["account_id"] == current["account_id"]
    return bool(stored.get("id") and stored["id"] == current.get("id"))


def managed_markers(marker):
    """Reconheça marcas antigas para recuperar playlists sem criar duplicatas."""
    if marker.startswith("[GenreFi:"):
        return (marker, marker.replace("[GenreFi:", "[SpotGenreFi:", 1))
    if marker.startswith("[SpotGenreFi:"):
        return (marker.replace("[SpotGenreFi:", "[GenreFi:", 1), marker)
    return (marker,)


def spotify_image(images):
    if not isinstance(images, list):
        return ""
    for image in images or []:
        value = image.get("url") if isinstance(image, dict) else None
        if not isinstance(value, str):
            continue
        parsed = urlparse(value)
        if (
            parsed.scheme == "https"
            and not parsed.username
            and not parsed.password
            and (parsed.hostname or "").endswith((".scdn.co", ".spotifycdn.com"))
        ):
            return value
    return ""


class TokenStore:
    def __init__(self, directory: Path):
        self.path = directory / "credentials.json"
        self.lock = threading.RLock()

    def read(self):
        with self.lock:
            if not self.path.exists():
                return {}
            return json.loads(self.path.read_text())

    def write(self, data):
        with self.lock:
            temporary = self.path.with_suffix(".tmp")
            descriptor = os.open(
                temporary, os.O_CREAT | os.O_TRUNC | os.O_WRONLY, 0o600
            )
            with os.fdopen(descriptor, "w") as handle:
                json.dump(data, handle)
            os.replace(temporary, self.path)

    def clear(self):
        with self.lock:
            self.path.unlink(missing_ok=True)
            self.path.with_suffix(".tmp").unlink(missing_ok=True)


class Spotify:
    api = "https://api.spotify.com/v1/"
    scopes = "user-library-read user-library-modify playlist-read-private playlist-read-collaborative playlist-modify-private"

    def __init__(self, settings):
        self.settings = settings
        self.tokens = TokenStore(settings.data_dir)
        self.http = httpx.Client(timeout=30, follow_redirects=False)
        self.token_lock = threading.RLock()
        self.cancel_event = threading.Event()
        self.idle_event = threading.Event()
        self.context = threading.local()

    @property
    def connected(self):
        return bool(self.tokens.read().get("refresh_token"))

    def authorization(self):
        if not self.settings.spotify_client_id:
            raise RemoteError("Configure SPOTIFY_CLIENT_ID para conectar sua conta.")
        verifier = secrets.token_urlsafe(64)
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
            .rstrip(b"=")
            .decode()
        )
        return verifier, "https://accounts.spotify.com/authorize?" + urlencode(
            {
                "client_id": self.settings.spotify_client_id,
                "response_type": "code",
                "redirect_uri": self.settings.redirect_uri,
                "scope": self.scopes,
                "code_challenge_method": "S256",
                "code_challenge": challenge,
            }
        )

    def exchange(self, code, verifier):
        response = self.http.post(
            "https://accounts.spotify.com/api/token",
            data={
                "grant_type": "authorization_code",
                "client_id": self.settings.spotify_client_id,
                "code": code,
                "redirect_uri": self.settings.redirect_uri,
                "code_verifier": verifier,
            },
        )
        if response.status_code != 200:
            raise RemoteError(
                "A conexão não foi concluída. Confira a URI de retorno e tente novamente."
            )
        self._save_token(response.json(), authorization=True)

    def _save_token(self, token, authorization=False):
        data = self.tokens.read()
        data.update(token)
        if authorization:
            data["authorized_at"] = time.time()
        data["expires_at"] = time.time() + token.get("expires_in", 3600) - 60
        if not data.get("refresh_token"):
            raise RemoteError(
                "O Spotify não devolveu a autorização de renovação. Conecte novamente."
            )
        self.tokens.write(data)

    def _access_token(self, force=False):
        with self.token_lock:
            data = self.tokens.read()
            if not data.get("refresh_token"):
                raise RemoteError("Conecte sua conta Spotify nas configurações.")
            if force or data.get("expires_at", 0) <= time.time():
                response = self.http.post(
                    "https://accounts.spotify.com/api/token",
                    data={
                        "grant_type": "refresh_token",
                        "refresh_token": data["refresh_token"],
                        "client_id": self.settings.spotify_client_id,
                    },
                )
                if response.status_code != 200:
                    try:
                        rejected = response.json()
                    except ValueError:
                        rejected = {}
                    if (
                        response.status_code == 400
                        and isinstance(rejected, dict)
                        and rejected.get("error") == "invalid_grant"
                    ):
                        self.tokens.clear()
                    raise RemoteError(
                        "A autorização expirou ou foi revogada. Conecte novamente para retomar."
                    )
                self._save_token(response.json())
                data = self.tokens.read()
            return data["access_token"]

    def _request(self, method, path, **kwargs):
        url = path if path.startswith("https://") else self.api + path.lstrip("/")
        parsed = urlparse(url)
        if (
            parsed.scheme != "https"
            or parsed.netloc != "api.spotify.com"
            or not parsed.path.startswith("/v1/")
        ):
            raise RemoteError("Destino de consulta inválido.")
        cancel_event = getattr(self.context, "cancel_event", self.idle_event)
        report = getattr(self.context, "report", None) or (lambda state, message: None)
        for attempt in range(4):
            check_stop(cancel_event)
            report("request", f"{method} api.spotify.com{parsed.path}")
            started = time.monotonic()
            token = self._access_token()
            try:
                response = self.http.request(
                    method, url, headers={"Authorization": "Bearer " + token}, **kwargs
                )
            except httpx.HTTPError:
                if method != "GET":
                    raise RemoteError(
                        "Resposta da gravação incerta. Retome para conferir o estado no Spotify."
                    ) from None
                if attempt == 3:
                    raise RemoteError(
                        "Falha de comunicação com o Spotify. Você pode retomar a sessão."
                    ) from None
                cancel_event.wait(2**attempt)
                check_stop(cancel_event)
                continue
            report(
                "response",
                f"HTTP {response.status_code} · {time.monotonic() - started:.1f}s",
            )
            if response.status_code == 401 and attempt == 0:
                self._access_token(force=True)
                continue
            if response.status_code == 429:
                try:
                    delay = float(response.headers.get("Retry-After", "30"))
                except ValueError:
                    delay = 30
                try:
                    body = response.json()
                    reason = body.get("reason") or body.get("error", {}).get("reason")
                except (ValueError, AttributeError):
                    reason = None
                if reason == "QUOTA_EXCEEDED" or delay > 60 or attempt == 3:
                    raise RateLimited(
                        "Limite do Spotify atingido. Aguarde e retome a sessão mais tarde."
                    )
                cancel_event.wait(max(delay, 1))
                check_stop(cancel_event)
                continue
            if response.status_code >= 500 and method == "GET" and attempt < 3:
                cancel_event.wait(2**attempt)
                check_stop(cancel_event)
                continue
            if response.status_code >= 400:
                raise SpotifyHTTPError(response.status_code)
            try:
                return response.json() if response.content else {}
            except ValueError:
                raise RemoteError(
                    "Spotify devolveu uma resposta sem JSON válido. Os dados anteriores foram preservados."
                ) from None
        raise RemoteError("O Spotify está indisponível. Retome a sessão mais tarde.")

    def read(self, path, **kwargs):
        return self._request("GET", path, **kwargs)

    def write(self, method, path, **kwargs):
        if method not in {"POST", "PUT", "DELETE"}:
            raise ValueError("Operação de gravação inválida.")
        return self._request(method, path, **kwargs)

    def pages(self, path):
        records = []
        seen = set()
        while path:
            if path in seen:
                raise RemoteError(
                    "A paginação do Spotify foi interrompida por uma resposta repetida."
                )
            seen.add(path)
            page = self.read(path)
            if (
                not isinstance(page, dict)
                or not isinstance(page.get("items"), list)
                or (page.get("next") is not None and not isinstance(page["next"], str))
            ):
                raise RemoteError(
                    "Paginação Spotify incompatível. Os dados anteriores foram preservados."
                )
            records.extend(page["items"])
            path = page.get("next")
        return records

    def complete_tracks(self, items, known=None):
        from app.track_data import missing_metadata, metadata

        candidates = {}
        for item in items:
            if isinstance(item, dict) and item.get("uri", "").startswith(
                "spotify:track:"
            ):
                uri = item["uri"]
                if uri not in candidates or not missing_metadata(item):
                    candidates[uri] = item
        known = known or {}

        def reusable(uri, item):
            cached = known.get(uri)
            return cached is not None and all(
                getattr(cached, key) == value
                for key, value in metadata(item).items()
                if key in {"title", "artists", "isrc", "duration_ms", "album_id"}
            )

        pending = [
            uri
            for uri, item in candidates.items()
            if missing_metadata(item) and not reusable(uri, item)
        ]
        for offset in range(0, len(pending), 50):
            batch = pending[offset : offset + 50]
            ids = [self.identifier(uri.rsplit(":", 1)[-1]) for uri in batch]
            try:
                response = self.read("tracks", params={"ids": ",".join(ids)})
                if not isinstance(response, dict) or not isinstance(
                    response.get("tracks"), list
                ):
                    raise RemoteError(
                        "Spotify devolveu metadados de faixas incompatíveis."
                    )
                entries = response["tracks"]
            except SpotifyHTTPError as error:
                if error.status_code not in (403, 404):
                    raise
                entries = []
                for identity in ids:
                    try:
                        entries.append(self.read("tracks/" + identity))
                    except SpotifyHTTPError as single:
                        if single.status_code not in (403, 404):
                            raise
            for item in entries:
                if isinstance(item, dict) and item.get("uri") in batch:
                    candidates[item["uri"]] = item
        return candidates

    def saved_tracks(self):
        return self.pages("me/tracks?limit=50")

    def available_playlists(self):
        # Personal permite ler playlists acessíveis de outros proprietários.
        return self.pages("me/playlists?limit=50")

    @staticmethod
    def identifier(value):
        if not re.fullmatch(r"[A-Za-z0-9]{1,80}", value):
            raise ValueError("Identificador Spotify inválido.")
        return value

    def playlist_contents(self, playlist_id):
        playlist_id = self.identifier(playlist_id)
        metadata = self.read(
            f"playlists/{playlist_id}", params={"fields": "snapshot_id,name"}
        )
        items = self.pages(f"playlists/{playlist_id}/items?limit=50")
        uris = []
        for entry in items:
            item = entry.get("item") or entry.get("track") or {}
            uris.append(item.get("uri", ""))
        return {
            "snapshot": metadata["snapshot_id"],
            "uris": uris,
            "name": metadata.get("name", ""),
        }

    def locate_managed(self, marker):
        return [
            playlist
            for playlist in self.pages("me/playlists?limit=50")
            if any(
                value in (playlist.get("description") or "")
                for value in managed_markers(marker)
            )
        ]

    def create_playlist(self, name, marker):
        return self.write(
            "POST",
            "me/playlists",
            json={
                "name": name,
                "public": False,
                "description": f"Gerenciada pelo GenreFi. {marker}",
            },
        )["id"]

    def replace_playlist(self, playlist_id, uris, name):
        playlist_id = self.identifier(playlist_id)
        self.write("PUT", f"playlists/{playlist_id}/items", json={"uris": uris[:100]})
        for offset in range(100, len(uris), 100):
            # POST é executado uma vez. Em falha incerta, a próxima tentativa recompõe pelo PUT.
            self.write(
                "POST",
                f"playlists/{playlist_id}/items",
                json={"uris": uris[offset : offset + 100]},
            )
        self.write("PUT", f"playlists/{playlist_id}", json={"name": name})

    def remove_likes(self, uris):
        self.write("DELETE", "me/library", params={"uris": ",".join(uris)})
