"""Conservative MusicBrainz matching with a single global request pace."""

import difflib
import os
import threading
import time

import httpx

from .domain import guess_region


BASE = "https://musicbrainz.org/ws/2"
_lock = threading.Lock()
_last_call = 0.0


class MusicBrainzError(RuntimeError):
    pass


def _get(http, path, params=None):
    global _last_call
    contact = os.getenv("MUSICBRAINZ_CONTACT", "").strip()
    if not contact or contact == "your-email@example.com":
        raise MusicBrainzError("Configure MUSICBRAINZ_CONTACT no .env antes de enriquecer.")
    with _lock:
        delay = 1.1 - (time.monotonic() - _last_call)
        if delay > 0:
            time.sleep(delay)
        _last_call = time.monotonic()
        response = http.get(BASE + path, params={**(params or {}), "fmt": "json"},
                            headers={"User-Agent": f"VerticeMusic/0.1 ({contact})", "Accept": "application/json"})
    if response.status_code == 404:
        return None
    if response.status_code in (429, 503):
        raise MusicBrainzError("MusicBrainz está limitando consultas. Tente continuar mais tarde.")
    if response.status_code >= 400:
        raise MusicBrainzError(f"MusicBrainz respondeu {response.status_code}.")
    return response.json()


def _score(recording, track):
    title = difflib.SequenceMatcher(None, (recording.get("title") or "").casefold(), track["name"].casefold()).ratio()
    credit = recording.get("artist-credit") or []
    artist = " ".join(item.get("name", "") for item in credit if isinstance(item, dict))
    artist_score = difflib.SequenceMatcher(None, artist.casefold(), track["artist"].casefold()).ratio()
    return title * 0.75 + artist_score * 0.25


def _language(work):
    values = work.get("languages") or ([work["language"]] if work.get("language") else [])
    values = [v for v in values if v]
    if not values:
        return None
    return values[0] if len(set(values)) == 1 else "mul"


def enrich(track, http=None):
    owns_http = http is None
    http = http or httpx.Client(timeout=30)
    try:
        recordings = []
        if track["isrc"]:
            data = _get(http, f"/isrc/{track['isrc']}", {"inc": "artist-credits"})
            recordings = (data or {}).get("recordings") or []
        if not recordings:
            query = f'recording:"{track["name"]}" AND artist:"{track["artist"].split(",")[0]}"'
            data = _get(http, "/recording", {"query": query, "limit": 5})
            recordings = (data or {}).get("recordings") or []
        if not recordings:
            return {"state": "unmatched", "error": "Nenhuma gravação encontrada."}
        candidate = max(recordings, key=lambda item: _score(item, track))
        if _score(candidate, track) < 0.62:
            return {"state": "unmatched", "error": "Correspondência externa incerta."}
        detail = _get(http, f"/recording/{candidate['id']}", {"inc": "genres+work-rels+releases"}) or {}
        genres = [g.get("name") for g in detail.get("genres") or [] if g.get("name")]
        releases = [r.get("date") for r in detail.get("releases") or [] if r.get("date")]
        date = min(releases) if releases else None
        languages = []
        for relation in detail.get("relations") or []:
            if relation.get("target-type") == "work" and (relation.get("work") or {}).get("id"):
                work = _get(http, f"/work/{relation['work']['id']}") or {}
                language = _language(work)
                if language:
                    languages.append(language)
        language = None if not languages else languages[0] if len(set(languages)) == 1 else "mul"
        return {"state": "matched", "recording_id": candidate["id"], "genres": genres,
                "release_date": date, "language": language, "region_hint": guess_region(language),
                "evidence": {"source": "MusicBrainz", "match_score": round(_score(candidate, track), 3)}}
    finally:
        if owns_http:
            http.close()
