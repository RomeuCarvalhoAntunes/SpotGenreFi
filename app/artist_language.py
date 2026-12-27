"""Última regra pessoal: idioma habitual de canto documentado do cantor principal."""

import hashlib
import json
from urllib.parse import urlsplit
from sqlalchemy import select
from app.db import get_setting, set_setting
from app.domain import LANGUAGES
from app.evidence import fresh, save_result
from app.jobs import check_stop
from app.models import Evidence, Track
from app.taxonomy import normalize
from app.track_data import recording_key

PROVIDER = "primary_artist_language"
VERSION = "primary-vocal-language-1"


def primary_artist(track):
    return track.artists[0] if track.artists else {}


def artist_key(artist):
    identity = {"id": artist.get("id", ""), "name": normalize(artist.get("name", ""))}
    return hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()


def save_vocal_profile(session, artist, language, url, statement):
    """Registra um fato previamente conferido na fonte, não uma resposta livre de LLM."""
    if (
        not artist.get("name")
        or language not in LANGUAGES
        or language in {"und", "mul", "zxx"}
        or urlsplit(url).scheme != "https"
        or not urlsplit(url).hostname
        or not statement.strip()
    ):
        raise ValueError("Informe cantor, idioma de canto e fonte documental HTTPS.")
    profile = {
        "artist": artist,
        "language": language,
        "url": url,
        "statement": statement.strip(),
        "basis": "documented_usual_singing_language",
        "role": "vocalist",
        "version": VERSION,
    }
    set_setting(session, "primary_vocal_profile:" + artist_key(artist), profile)


def fallback_resolution(track, evidence):
    from app.language_resolution import LanguageResolution

    for item in evidence:
        p = item.payload
        if (
            item.provider == PROVIDER
            and fresh(item, track=track)
            and p.get("_identity") == recording_key(track)
            and p.get("rule_version") == VERSION
            and p.get("matched") is True
            and p.get("inferred") is True
            and p.get("artist_key") == artist_key(primary_artist(track))
            and p.get("basis") == "documented_usual_singing_language"
            and p.get("role") == "vocalist"
            and p.get("statement")
            and urlsplit(item.url or "").scheme == "https"
            and p.get("language") in LANGUAGES
            and p.get("language") not in {"und", "mul", "zxx"}
        ):
            code = p["language"]
            return LanguageResolution(
                code,
                (code,),
                "Regra pessoal · idioma habitual de canto do cantor principal · "
                + primary_artist(track).get("name", ""),
                inferred=True,
            )
    return None


def apply_primary_artist_fallback(service, job_id, uris):
    from app.language_decisions import apply_language, unresolved_query

    changed = eligible = 0
    with service.db.session() as session:
        for track in session.scalars(unresolved_query().where(Track.uri.in_(uris))):
            check_stop(service.cancel_event)
            artist = primary_artist(track)
            profile = get_setting(
                session, "primary_vocal_profile:" + artist_key(artist), {}
            )
            if profile.get("version") != VERSION or profile.get("role") != "vocalist":
                continue
            eligible += 1
            payload = {
                **profile,
                "matched": True,
                "inferred": True,
                "scope": "artist",
                "artist_key": artist_key(artist),
                "rule_version": VERSION,
                "_identity": recording_key(track),
                "_schema": 2,
            }
            save_result(
                session,
                track.uri,
                PROVIDER,
                "matched",
                payload,
                profile["url"],
                job_id=job_id,
                metadata={"requests": 0},
            )
            session.flush()
            changed += apply_language(
                session,
                track,
                list(
                    session.scalars(
                        select(Evidence).where(Evidence.track_uri == track.uri)
                    )
                ),
                strict=True,
            )
    return {"eligible": eligible, "changed": changed, "inferred": True}
