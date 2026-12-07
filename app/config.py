from dataclasses import dataclass
from pathlib import Path
import os

from dotenv import load_dotenv


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    spotify_client_id: str = ""
    redirect_uri: str = "http://127.0.0.1:8000/auth/callback"
    lastfm_key: str = ""
    contact: str = ""
    lastfm_workers: int = 4
    lrclib_workers: int = 4

    @classmethod
    def from_env(cls):
        load_dotenv(override=False)
        return cls(
            data_dir=Path(os.getenv("SPOTGENREFI_DATA_DIR", "data")),
            spotify_client_id=os.getenv("SPOTIFY_CLIENT_ID", ""),
            redirect_uri=os.getenv("SPOTIFY_REDIRECT_URI", cls.redirect_uri),
            lastfm_key=os.getenv("LASTFM_API_KEY", ""),
            contact=os.getenv("MUSICBRAINZ_CONTACT", ""),
            lastfm_workers=max(1, min(8, int(os.getenv("LASTFM_WORKERS", "4")))),
            lrclib_workers=max(1, min(8, int(os.getenv("LRCLIB_WORKERS", "4")))),
        )
