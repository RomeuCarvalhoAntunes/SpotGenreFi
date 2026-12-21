from types import SimpleNamespace

import pytest

from app.language_resolution import resolve_language
from app.language_detection import LANGUAGE_ANALYSIS_VERSION


def evidence(
    provider, *, language=None, scope="recording", tags=(), matched=True, **extra
):
    return SimpleNamespace(
        provider=provider,
        error="",
        fetched_at="2000-01-01T00:00:00+00:00",
        payload={
            "matched": matched,
            "scope": scope,
            "tags": list(tags),
            "language": language,
            **extra,
        },
    )


def track(manual=""):
    return SimpleNamespace(
        uri="domain:language",
        title="Domain",
        artists=[],
        duration_ms=0,
        isrc="",
        album="",
        manual_language=manual,
    )


@pytest.mark.parametrize(
    "tags", [["brazilian"], ["brasil"], ["brazil"], ["BRASILEIRO"]]
)
def test_approved_personal_rule_defines_brazilian_portuguese_without_lyrics(tags):
    result = resolve_language(track(), [evidence("lastfm", tags=tags)])
    assert result.language == "pt-BR" and result.inferred
    assert "Regra pessoal" in result.origin


@pytest.mark.parametrize("scope", ["artist", "release", None])
def test_context_tags_do_not_define_language(scope):
    assert (
        resolve_language(
            track(), [evidence("lastfm", scope=scope, tags=["brazilian"])]
        ).language
        == "und"
    )


def test_known_or_manual_foreign_language_overrides_country_hint():
    items = [evidence("lastfm", tags=["brazilian"]), evidence("lrclib", language="en")]
    assert resolve_language(track(), items).language == "en"
    assert resolve_language(track("es"), items).language == "es"
    assert (
        resolve_language(
            track(), items[:1] + [evidence("lrclib", language="pt")]
        ).language
        == "pt-BR"
    )


def test_explicit_language_tags_conflicts_and_current_mixed_results():
    assert (
        resolve_language(track(), [evidence("lastfm", tags=["spanish"])]).language
        == "es"
    )
    conflict = resolve_language(
        track(),
        [evidence("lrclib", language="en"), evidence("lastfm", tags=["spanish"])],
    )
    assert conflict.language == "und" and conflict.conflict
    mixed = resolve_language(
        track(),
        [
            evidence(
                "lrclib",
                language="mul",
                language_analysis_version=LANGUAGE_ANALYSIS_VERSION,
            ),
            evidence("lastfm", tags=["brazilian"]),
        ],
    )
    assert mixed.language == "mul"
    old = resolve_language(
        track(),
        [evidence("lrclib", language="mul"), evidence("lastfm", tags=["brazilian"])],
    )
    assert old.language == "pt-BR" and old.inferred
    assert (
        resolve_language(
            track(), [evidence("lastfm", tags=["brazilian"], matched=False)]
        ).language
        == "und"
    )


def test_lyrics_detection_and_regional_rule_are_never_presented_as_manual_confirmation():
    result = resolve_language(
        track(),
        [evidence("lrclib", language="en", language_analysis_version="lyrics-2")],
    )
    assert result.language == "en" and "Análise automática da letra" in result.origin
    result = resolve_language(
        track(),
        [evidence("lrclib", language="pt"), evidence("lastfm", tags=["brasil"])],
    )
    assert result.language == "pt-BR" and result.inferred
    assert "Análise automática" in result.origin and "regra pessoal" in result.origin
