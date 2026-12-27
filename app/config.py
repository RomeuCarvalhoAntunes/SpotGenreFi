from dataclasses import dataclass, field
from pathlib import Path
import os

from dotenv import load_dotenv


def app_env(name, default=""):
    """Prefira GENREFI_* e aceite o .env anterior sem alterar os dados do usuário."""
    return os.getenv(f"GENREFI_{name}", os.getenv(f"SPOTGENREFI_{name}", default))


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    spotify_client_id: str = ""
    redirect_uri: str = "http://127.0.0.1:8000/auth/callback"
    lastfm_key: str = ""
    contact: str = ""
    lastfm_workers: int = 4
    lrclib_workers: int = 4
    discogs_token: str = ""
    discogs_workers: int = 2
    lastfm_mode: str = "api"
    lastfm_browser_channel: str = ""
    lastfm_browser_headless: bool = True
    codex_binary: str = "codex"
    codex_timeout: int = 180
    genius_access_token: str = field(default="", repr=False)

    @classmethod
    def from_env(cls):
        load_dotenv(override=False)
        return cls(
            data_dir=Path(app_env("DATA_DIR", "data")),
            spotify_client_id=os.getenv("SPOTIFY_CLIENT_ID", ""),
            redirect_uri=os.getenv("SPOTIFY_REDIRECT_URI", cls.redirect_uri),
            lastfm_key=os.getenv("LASTFM_API_KEY", ""),
            contact=os.getenv("MUSICBRAINZ_CONTACT", ""),
            lastfm_workers=max(1, min(8, int(os.getenv("LASTFM_WORKERS", "4")))),
            lrclib_workers=max(1, min(8, int(os.getenv("LRCLIB_WORKERS", "4")))),
            discogs_token=os.getenv("DISCOGS_TOKEN", ""),
            discogs_workers=max(1, min(4, int(os.getenv("DISCOGS_WORKERS", "2")))),
            lastfm_mode=os.getenv("LASTFM_MODE", "api").strip().lower(),
            lastfm_browser_channel=os.getenv("LASTFM_BROWSER_CHANNEL", "").strip(),
            lastfm_browser_headless=os.getenv("LASTFM_BROWSER_HEADLESS", "true")
            .strip()
            .lower()
            not in {"false", "0", "no"},
            codex_binary=app_env("CODEX_BINARY", "codex"),
            codex_timeout=max(30, min(300, int(app_env("CODEX_TIMEOUT", "180")))),
            genius_access_token=os.getenv("GENIUS_ACCESS_TOKEN", "").strip(),
        )
