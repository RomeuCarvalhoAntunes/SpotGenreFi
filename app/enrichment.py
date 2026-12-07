"""Consultas por gravação. Letras permanecem somente na memória da análise."""

from collections import Counter
from functools import lru_cache
import re
import time
import threading
from urllib.parse import urlparse
from urllib.parse import quote

import httpx

from app.spotify import RemoteError, RateLimited
from app.taxonomy import normalize
from app.jobs import RequestGate, check_stop


@lru_cache(maxsize=1)
def language_detector():
    from lingua import LanguageDetectorBuilder

    return LanguageDetectorBuilder.from_all_languages().with_low_accuracy_mode().build()


def analyze_lyrics(text):
    text = re.sub(r"\[[^\]]*\]", "", text)
    if len(text.split()) < 8:
        return {
            "language": "und",
            "reason": "Letra curta para identificação confiável.",
        }
    counts = Counter()
    for result in language_detector().detect_multiple_languages_of(text):
        counts[result.language.iso_code_639_1.name.lower()] += result.word_count
    if not counts:
        return {"language": "und"}
    winner, count = counts.most_common(1)[0]
    total = sum(counts.values())
    language = winner if count / total > 0.5 else "mul"
    # O identificador reconhece português; a variante brasileira requer evidência explícita.
    return {
        "language": language,
        "languages": dict(counts),
        "dominant_share": round(count / total, 3),
    }


def version_terms(title):
    words = normalize(title)
    return {
        term
        for term in (
            "live",
            "ao vivo",
            "remix",
            "instrumental",
            "acoustic",
            "acustico",
            "remaster",
        )
        if term in words
    }


def same_recording(track, title, artists, duration=None):
    if normalize(track.title) != normalize(title) or version_terms(
        track.title
    ) != version_terms(title):
        return False
    expected = {normalize(artist["name"]) for artist in track.artists}
    actual = {normalize(name) for name in artists}
    if not expected or not actual or not expected <= actual:
        return False
    if (
        duration is not None
        and track.duration_ms
        and abs(track.duration_ms - duration) > 2000
    ):
        return False
    return True


class Enricher:
    def __init__(self, settings):
        self.settings = settings
        self.http = httpx.Client(
            timeout=25,
            headers={
                "User-Agent": f"SpotGenreFi/1.0 ({settings.contact or 'personal local catalog'})",
            },
        )
        self.cancel_event = threading.Event()
        self.context = threading.local()
        self.provider_events = {
            name: threading.Event() for name in ("musicbrainz", "lastfm", "lrclib")
        }
        self.gates = {
            "musicbrainz.org": RequestGate(1.1),
            "ws.audioscrobbler.com": RequestGate(0.5),
            "lrclib.net": RequestGate(0.25),
        }

    def request(self, url, params=None):
        gate = self.gates[urlparse(url).hostname]
        source_name = {
            "musicbrainz.org": "musicbrainz",
            "ws.audioscrobbler.com": "lastfm",
            "lrclib.net": "lrclib",
        }[urlparse(url).hostname]
        for attempt in range(3):
            report = getattr(self.context, "report", None) or (
                lambda state, message: None
            )
            gate.wait(self.cancel_event, self.provider_events[source_name], report)
            report("request", f"GET {urlparse(url).hostname}{urlparse(url).path}")
            started = time.monotonic()
            try:
                response = self.http.get(url, params=params)
            except httpx.HTTPError:
                report("retry", "Falha de comunicação. Preparando nova tentativa.")
                if attempt == 2:
                    raise RemoteError(
                        "Consulta indisponível. Retome para tentar novamente."
                    ) from None
                self.cancel_event.wait(2**attempt)
                check_stop(self.cancel_event)
                continue
            report(
                "response",
                f"HTTP {response.status_code} · {time.monotonic() - started:.1f}s",
            )
            if response.status_code == 404:
                return None
            if response.status_code in (429, 503):
                try:
                    delay = max(1, float(response.headers.get("Retry-After", "5")))
                except ValueError:
                    delay = 5
                gate.defer(delay)
                report("waiting", f"Limite da fonte. Nova tentativa em {delay:.0f}s.")
                if delay > 60 or attempt == 2:
                    raise RateLimited(
                        "Fonte temporariamente limitada. Retome a consulta mais tarde."
                    )
                self.cancel_event.wait(delay)
                check_stop(self.cancel_event)
                continue
            if response.status_code != 200:
                raise RemoteError(f"Fonte respondeu {response.status_code}.")
            try:
                data = response.json()
            except ValueError:
                raise RemoteError(
                    "A fonte devolveu uma resposta incompatível."
                ) from None
            if not isinstance(data, dict):
                raise RemoteError("A fonte devolveu uma estrutura incompatível.")
            return data
        raise RemoteError("Fonte indisponível.")

    def musicbrainz(self, track):
        if not self.settings.contact:
            raise RemoteError(
                "Configure MUSICBRAINZ_CONTACT para identificar as consultas."
            )

        def escape(value):
            return value.replace("\\", "\\\\").replace('"', '\\"')

        query = (
            f"isrc:{track.isrc}"
            if track.isrc
            else f'recording:"{escape(track.title)}" AND artist:"{escape(track.artists[0]["name"] if track.artists else "")}"'
        )
        data = (
            self.request(
                "https://musicbrainz.org/ws/2/recording",
                {"query": query, "fmt": "json", "limit": 10},
            )
            or {}
        )
        candidates = []
        for recording in data.get("recordings", []):
            artists = [
                credit.get("artist", {}).get("name", "")
                for credit in recording.get("artist-credit", [])
                if isinstance(credit, dict)
            ]
            if same_recording(
                track, recording.get("title", ""), artists, recording.get("length")
            ):
                candidates.append(recording)
        if len(candidates) != 1:
            return {
                "matched": False,
                "reason": "Gravação ausente ou com correspondências ambíguas.",
            }, "https://musicbrainz.org"
        recording = candidates[0]
        tags = [
            tag["name"] for tag in recording.get("tags", []) if tag.get("count", 0) > 0
        ]
        payload = {
            "matched": True,
            "tags": tags,
            "recording_date": recording.get("first-release-date", ""),
            "recording_id": recording["id"],
        }
        return payload, "https://musicbrainz.org/recording/" + recording["id"]

    def lastfm(self, track):
        if not self.settings.lastfm_key:
            raise RemoteError("Configure LASTFM_API_KEY para consultar tags por faixa.")
        artist = track.artists[0]["name"] if track.artists else ""
        data = (
            self.request(
                "https://ws.audioscrobbler.com/2.0/",
                {
                    "method": "track.getInfo",
                    "artist": artist,
                    "track": track.title,
                    "api_key": self.settings.lastfm_key,
                    "format": "json",
                    "autocorrect": 0,
                },
            )
            or {}
        )
        if data.get("error") == 29:
            raise RateLimited(
                "Last.fm limitou as consultas. A fonte foi pausada nesta sessão."
            )
        if data.get("error"):
            raise RemoteError("Last.fm não disponibilizou informações desta faixa.")
        item = data.get("track", {})
        duration = int(item.get("duration", 0) or 0) or None
        matched = same_recording(
            track,
            item.get("name", ""),
            [item.get("artist", {}).get("name", "")],
            duration,
        )
        tags = (
            [tag["name"] for tag in item.get("toptags", {}).get("tag", [])]
            if matched
            else []
        )
        url = f"https://www.last.fm/music/{quote(artist, safe='')}/_/{quote(track.title, safe='')}"
        return {
            "matched": matched,
            "tags": tags,
            "reason": "Evidência consultada por faixa.",
        }, url

    def lrclib(self, track):
        artist = track.artists[0]["name"] if track.artists else ""
        item = self.request(
            "https://lrclib.net/api/get",
            {
                "artist_name": artist,
                "track_name": track.title,
                "album_name": track.album,
                "duration": track.duration_ms / 1000,
            },
        )
        url = "https://lrclib.net"
        if not item:
            return {"matched": False, "reason": "Letra não encontrada."}, url
        matched = same_recording(
            track,
            item.get("trackName", ""),
            [item.get("artistName", "")],
            int(item.get("duration", 0) * 1000),
        )
        if not matched:
            return {
                "matched": False,
                "reason": "Identidade ou versão da letra incerta.",
            }, url
        instrumental = item.get("instrumental") is True
        text = item.get("plainLyrics") or item.get("syncedLyrics") or ""
        if instrumental and text.strip():
            return {
                "matched": True,
                "conflict": True,
                "reason": "A fonte indicou instrumental e também forneceu letra.",
            }, url
        analysis = (
            {"language": "zxx", "instrumental": True}
            if instrumental
            else analyze_lyrics(text)
        )
        return {"matched": True, **analysis, "record_id": item.get("id")}, url
