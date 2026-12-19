"""Idioma declarado pela API oficial; sem persistir letras e sem buscas aproximadas."""

import re
from math import isfinite
from app.domain import LANGUAGES
from app.evidence import SourceError


def valid_isrc(value):
    return (
        isinstance(value, str)
        and re.fullmatch(r"[A-Za-z]{2}[A-Za-z0-9]{3}[0-9]{7}", value) is not None
    )


def decode_musixmatch(data):
    message = data.get("message") if isinstance(data, dict) else None
    header = message.get("header") if isinstance(message, dict) else None
    status = header.get("status_code") if isinstance(header, dict) else None
    if type(status) is not int:
        raise SourceError(
            "invalid_response", "Musixmatch devolveu um envelope incompatível."
        )
    if status == 404:
        return None
    if status in {401, 403}:
        raise SourceError(
            "authorization",
            "Musixmatch rejeitou a chave ou a permissão de acesso.",
            200,
            status,
        )
    if status == 402:
        raise SourceError(
            "configuration",
            "A cota do Musixmatch foi esgotada. Confira seu plano antes de retomar.",
            200,
            status,
        )
    if status == 429:
        raise SourceError("rate_limit", "Musixmatch limitou as consultas.", 200, status)
    if status >= 500:
        raise SourceError(
            "unavailable", "Musixmatch está temporariamente indisponível.", 200, status
        )
    body = message.get("body")
    if status != 200 or not isinstance(body, dict):
        raise SourceError(
            "invalid_response",
            "Musixmatch devolveu uma resposta incompatível.",
            200,
            status,
        )
    return body


def validate_recording(track, recording):
    from app.enrichment import same_recording

    if not isinstance(recording, dict) or not valid_isrc(track.isrc):
        return False
    if (
        not isinstance(recording.get("track_isrc"), str)
        or recording["track_isrc"].upper() != track.isrc.upper()
    ):
        return False
    if type(recording.get("track_id")) is not int or recording["track_id"] <= 0:
        return False
    length = recording.get("track_length")
    if (
        type(length) not in (int, float)
        or not isfinite(length)
        or length <= 0
        or not track.duration_ms
        or not isinstance(recording.get("track_name"), str)
        or not isinstance(recording.get("artist_name"), str)
    ):
        return False
    return same_recording(
        track,
        recording.get("track_name", ""),
        [recording.get("artist_name", "")],
        round(length * 1000),
    )


def language_payload(recording, lyrics):
    if not isinstance(lyrics, dict):
        raise SourceError(
            "invalid_response", "Musixmatch não informou os metadados da letra."
        )
    payload = {
        "matched": True,
        "scope": "recording",
        "recording_match": True,
        "track_id": recording["track_id"],
        "lyrics_id": lyrics.get("lyrics_id"),
        "identity_method": "verified_isrc_full_credit_duration",
        "language_metadata_version": "musixmatch-language-1",
        "analysis_method": "provider_declared_language",
        "provider_verified": type(lyrics.get("verified")) is int
        and lyrics["verified"] == 1,
    }
    if lyrics.get("restricted") in (True, 1):
        return {
            **payload,
            "reason": "Conteúdo restrito pelo provedor; idioma não aplicado.",
        }
    code = lyrics.get("lyrics_language")
    text = lyrics.get("lyrics_body") or ""
    if not isinstance(text, str):
        raise SourceError("invalid_response", "Musixmatch devolveu texto incompatível.")
    language = code if isinstance(code, str) and code in LANGUAGES else "und"
    instrumental = lyrics.get("instrumental") in (True, 1) or recording.get(
        "instrumental"
    ) in (True, 1)
    if instrumental and (language not in {"und", "zxx"} or text.strip()):
        return {
            **payload,
            "conflict": True,
            "reason": "A indicação instrumental diverge dos metadados de letra.",
        }
    if instrumental:
        language = "zxx"
    if language in {"und", "mul"}:
        return {
            **payload,
            "reason": "O provedor não declarou um idioma predominante utilizável.",
        }
    if not payload["provider_verified"]:
        return {
            **payload,
            "language_candidate": language,
            "reason": "Idioma informado em registro sem verificação do provedor; requer revisão.",
        }
    return {
        **payload,
        "language": language,
        "instrumental": instrumental,
        "reason": "Idioma explicitamente declarado em registro marcado como verificado pelo provedor.",
    }
