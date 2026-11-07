"""Spotify OAuth and Web API adapter. All user-visible writes are explicit calls."""

import base64
import hashlib
import json
import os
import secrets
import time
from urllib.parse import urlencode

import httpx

from .db import connect, setting, set_setting
from .domain import infer_version


API = "https://api.spotify.com/v1"
ACCOUNTS = "https://accounts.spotify.com"
SCOPES = "user-library-read user-library-modify playlist-read-private playlist-read-collaborative playlist-modify-private playlist-modify-public"


class SpotifyError(RuntimeError):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


def client_id():
    return os.getenv("SPOTIFY_CLIENT_ID", "").strip()


def redirect_uri():
    return os.getenv("SPOTIFY_REDIRECT_URI", "http://127.0.0.1:8000/auth/callback")


def new_authorization():
    if not client_id():
        raise SpotifyError("Configure SPOTIFY_CLIENT_ID no arquivo .env.")
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    with connect() as db:
        set_setting(db, "oauth_pending", json.dumps({"state": state, "verifier": verifier, "created": time.time()}))
    query = urlencode({
        "response_type": "code", "client_id": client_id(), "scope": SCOPES,
        "redirect_uri": redirect_uri(), "state": state,
        "code_challenge_method": "S256", "code_challenge": challenge,
    })
    return f"{ACCOUNTS}/authorize?{query}"


def finish_authorization(code, state):
    with connect() as db:
        pending = json.loads(setting(db, "oauth_pending", "{}"))
        if not pending or pending.get("state") != state or time.time() - pending.get("created", 0) > 600:
            raise SpotifyError("Autorização expirada ou estado inválido. Tente conectar novamente.")
        set_setting(db, "oauth_pending", "{}")
    with httpx.Client(timeout=30) as http:
        response = http.post(f"{ACCOUNTS}/api/token", data={
            "grant_type": "authorization_code", "code": code,
            "redirect_uri": redirect_uri(), "client_id": client_id(),
            "code_verifier": pending["verifier"],
        })
        if response.status_code != 200:
            raise SpotifyError(f"Falha ao obter token: {response.status_code}", response.status_code)
        token = response.json()
    token["expires_at"] = time.time() + token.get("expires_in", 3600) - 60
    with connect() as db:
        set_setting(db, "spotify_token", json.dumps(token))


class SpotifyClient:
    def __init__(self, http=None):
        self.http = http or httpx.Client(timeout=30)
        self.owns_http = http is None

    def close(self):
        if self.owns_http:
            self.http.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def token(self):
        with connect() as db:
            saved = setting(db, "spotify_token")
        if not saved:
            raise SpotifyError("Conecte sua conta Spotify primeiro.")
        token = json.loads(saved)
        if token.get("expires_at", 0) > time.time():
            return token["access_token"]
        response = self.http.post(f"{ACCOUNTS}/api/token", data={
            "grant_type": "refresh_token", "refresh_token": token["refresh_token"],
            "client_id": client_id(),
        })
        if response.status_code != 200:
            raise SpotifyError("A sessão Spotify expirou. Reconecte sua conta.", response.status_code)
        fresh = response.json()
        token.update(fresh)
        token["expires_at"] = time.time() + fresh.get("expires_in", 3600) - 60
        with connect() as db:
            set_setting(db, "spotify_token", json.dumps(token))
        return token["access_token"]

    def request(self, method, path, *, params=None, payload=None):
        url = API + path
        for attempt in range(5):
            response = self.http.request(method, url, params=params, json=payload,
                                         headers={"Authorization": f"Bearer {self.token()}"})
            if response.status_code == 429:
                delay = min(float(response.headers.get("Retry-After", "2")), 60)
                time.sleep(max(delay, 1))
                continue
            if response.status_code >= 500 and attempt < 4:
                time.sleep(2 ** attempt)
                continue
            if response.status_code >= 400:
                try:
                    detail = response.json()
                except ValueError:
                    detail = response.text[:200]
                raise SpotifyError(f"Spotify {response.status_code}: {detail}", response.status_code)
            return response.json() if response.content else {}
        raise SpotifyError("Spotify limitou as requisições repetidamente.", 429)

    def pages(self, path, limit=50):
        offset = 0
        while True:
            data = self.request("GET", path, params={"limit": limit, "offset": offset})
            yield from data.get("items") or []
            if not data.get("next"):
                break
            offset += limit


def normalize_track(raw):
    if not raw or not raw.get("uri"):
        return None
    album = raw.get("album") or {}
    artists = raw.get("artists") or []
    title = raw.get("name") or "Faixa sem título"
    return {
        "spotify_uri": raw["uri"], "name": title,
        "artist": ", ".join(a.get("name", "") for a in artists),
        "album": album.get("name") or "",
        "isrc": (raw.get("external_ids") or {}).get("isrc"),
        "album_release_date": album.get("release_date"),
        "release_precision": album.get("release_date_precision"),
        "version_type": infer_version(title),
        "publish_excluded": int(raw["uri"].startswith("spotify:local:")),
    }


def fetch_snapshot(client, generated_ids=()):
    profile = client.request("GET", "/me")
    account_id = profile.get("id")
    records, sources, playlist_ids, skipped = {}, [], [], []
    for ordinal, item in enumerate(client.pages("/me/tracks")):
        track = normalize_track(item.get("track"))
        if not track:
            continue
        records[track["spotify_uri"]] = track
        sources.append({"track_uri": track["spotify_uri"], "kind": "liked", "source_id": "",
                        "source_name": "Músicas curtidas", "added_at": item.get("added_at"), "ordinal": ordinal})
    for playlist in client.pages("/me/playlists"):
        pid = playlist.get("id")
        if not pid:
            continue
        owner = (playlist.get("owner") or {}).get("id")
        if owner != account_id and not playlist.get("collaborative"):
            continue
        try:
            items = list(client.pages(f"/playlists/{pid}/items", limit=50))
        except SpotifyError as exc:
            if exc.status == 403:
                skipped.append(playlist.get("name") or pid)
                continue
            raise
        playlist_ids.append(pid)
        kind = "managed" if pid in generated_ids else "playlist"
        for ordinal, item in enumerate(items):
            track = normalize_track(item.get("item") or item.get("track"))
            if not track:
                continue
            records[track["spotify_uri"]] = track
            sources.append({"track_uri": track["spotify_uri"], "kind": kind, "source_id": pid,
                            "source_name": playlist.get("name") or "", "added_at": item.get("added_at"), "ordinal": ordinal})
    return records, sources, playlist_ids, skipped
