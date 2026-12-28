"""Metadados Genius são candidatos; idioma automático exige prova do texto."""

from app.language_detection import LANGUAGE_ANALYSIS_VERSION


def text_verified(payload):
    if payload.get("conflict") or not payload.get("lyrics_found"):
        return False
    if payload.get("instrumental") is True:
        return payload.get("verification_method") == "explicit_instrumental_marker"
    code = payload.get("language")
    counts = payload.get("languages", {})
    words = payload.get("analyzed_words", 0)
    return bool(
        code not in {None, "und", "mul"}
        and payload.get("language_analysis_version") == LANGUAGE_ANALYSIS_VERSION
        and type(words) is int
        and words >= 40
        and isinstance(counts, dict)
        and isinstance(counts.get(code), (int, float))
        and counts[code] > words / 2
        and payload.get("source_text_hash")
    )
