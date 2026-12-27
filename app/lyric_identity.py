"""Identidade da letra e a regra pessoal de título + artista principal."""

import re
from types import SimpleNamespace

from app.enrichment import artist_words, same_recording, version_terms, words
from app.taxonomy import normalize

PERSONAL_MATCH = "title_primary_artist"
VERSION_WORDS = re.compile(
    r"\b(?:live|ao vivo|remix|acoustic|acustico|remaster\w*|radio(?: edit| version)?|album version|single version|edit|feat\w*|ft|with|part|participacao|participacoes|papasessions?)\b",
    re.I,
)


def song_title(value):
    value = (
        normalize(value or "")
        .replace(" – ", " - ")
        .replace(" — ", " - ")
        .replace("'", "")
        .replace("’", "")
    )
    value = re.sub(
        r"^(?:lyrics(?: for)?|letras?(?: de)?|lirik|paroles(?: de)?|chords(?: for)?)\s+",
        "",
        value,
    )
    value = re.sub(r"\s+(?:lyrics|letras?|paroles|chords|cifras?)\s*$", "", value)
    value = re.sub(
        r"\([^)]*\)|\[[^]]*\]",
        lambda m: " " if VERSION_WORDS.search(m.group()) else m.group(),
        value,
    )
    value = re.split(
        r"\s+-\s+(?=(?:\d{4}\s+)?(?:live\b|ao vivo\b|remix\b|remaster\w*\b|radio\b|acoustic\b|acustico\b|single version\b|album version\b|edit\b|feat\b))",
        value,
        maxsplit=1,
    )[0]
    value = re.split(r"\s+(?:feat\.?|ft\.?|featuring)\s+", value, maxsplit=1)[0]
    return words(value)


def matches_recording(track, title, artists, duration=None):
    if not same_recording(track, title, artists, duration):
        return False
    candidate = SimpleNamespace(
        title=title,
        artists=[{"name": name} for name in artists],
        duration_ms=duration or 0,
    )
    return same_recording(
        candidate,
        track.title,
        [a["name"] for a in track.artists if a.get("name")],
        track.duration_ms,
    )


def identity_rule(track, title, artists, duration=None, *, relaxed=False):
    if matches_recording(track, title, artists, duration):
        return "recording_identity"
    if not relaxed or not artists or not track.artists:
        return ""
    # Uma versão instrumental não herda o idioma da letra de outra versão.
    if ("instrumental" in version_terms(track.title)) != (
        "instrumental" in version_terms(title)
    ):
        return ""
    expected = artist_words(track.artists[0].get("name", ""))
    actual = re.split(
        r"\s+(?:feat\.?|ft\.?|featuring|with)\s+", artists[0], maxsplit=1, flags=re.I
    )[0]
    if (
        expected
        and (
            artist_words(actual) == expected
            or re.sub(r"^mc\s+", "", artist_words(actual))
            == re.sub(r"^mc\s+", "", expected)
        )
        and song_title(track.title)
        and song_title(track.title) == song_title(title)
    ):
        return PERSONAL_MATCH
    return ""
