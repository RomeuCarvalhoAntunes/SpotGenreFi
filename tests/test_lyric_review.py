import pytest
from app.evidence import SourceError
from app.lyric_review import analyze_spans, trusted_review, REVIEW_VERSION
from app.language_resolution import resolve_language
from app.models import Track, Evidence
from app.track_data import recording_key


def span(start, end, code, kind="language"):
    return {"start": start, "end": end, "language": code, "kind": kind}


def test_unique_plurality_can_be_dominant_without_absolute_majority():
    result = analyze_spans(
        100, [span(0, 40, "pt"), span(40, 75, "es"), span(75, 100, "en")]
    )
    assert result["language"] == "pt" and result["dominant_share"] == 0.4
    assert result["language_bearing_words"] == 100


def test_uncertainty_and_equal_counts_cannot_be_forced_into_a_language():
    assert (
        analyze_spans(
            100,
            [span(0, 45, "pt"), span(45, 90, "es"), span(90, 100, "und", "uncertain")],
        )["language"]
        == "mul"
    )
    assert (
        analyze_spans(100, [span(0, 50, "pt"), span(50, 100, "es")])["language"]
        == "mul"
    )


def test_vocalizations_do_not_invent_another_language_or_instrumental_status():
    result = analyze_spans(
        100, [span(0, 20, "pt"), span(20, 100, "und", "vocalization")]
    )
    assert result["language"] == "pt" and result["vocalization_words"] == 80
    assert result["dominant_share"] == 1
    assert (
        analyze_spans(100, [span(0, 100, "und", "vocalization")])["language"] == "und"
    )


@pytest.mark.parametrize(
    "spans",
    [
        [span(1, 10, "en")],
        [span(0, 5, "en")],
        [span(0, 6, "en"), span(5, 10, "pt")],
        [span(0, 11, "en")],
        [span(False, 10, "en")],
        [span(0, 10, "unknown-code")],
        [span(0, 10, "pt", "vocalization")],
    ],
)
def test_invented_incomplete_or_overlapping_ranges_are_rejected(spans):
    with pytest.raises(SourceError):
        analyze_spans(10, spans)


def test_verified_word_review_has_precedence_but_not_over_manual_decisions():
    track = Track(
        uri="domain:review",
        title="Example",
        artists=[],
        manual_language="",
        language="und",
    )
    old = Evidence(
        provider="lrclib",
        payload={
            "matched": True,
            "language": "mul",
            "language_analysis_version": "lyrics-3",
        },
    )
    review = Evidence(
        provider="lyrics_semantic_review",
        url="https://lrclib.net/api/get/123",
        payload={
            "matched": True,
            "language": "pt",
            "language_review_version": REVIEW_VERSION,
            "language_review_verified": True,
            "source_text_hash": "a" * 64,
            "record_id": 123,
            "_identity": recording_key(track),
        },
    )
    assert resolve_language(track, [old, review], strict=True).language == "pt"
    track.manual_language = "es"
    assert resolve_language(track, [old, review], strict=True).language == "es"
    track.manual_language = ""
    review.payload = {**review.payload, "_identity": "another-track"}
    assert trusted_review(track, [review]) is None


def test_segment_classification_uses_actual_counts_and_rejects_missing_labels(
    monkeypatch,
):
    from app.language_llm_client import CodexLanguageClient

    song = {
        "id": "s",
        "segments": [
            {"id": "0", "text": "We walk home", "word_count": 3},
            {"id": "1", "text": "Nos vamos", "word_count": 2},
        ],
    }

    def request(*args, **kwargs):
        assert kwargs["browse"] is False
        return {
            "items": [
                {
                    "id": "s",
                    "segments": [
                        {"id": "0", "language": "en", "kind": "language"},
                        {"id": "1", "language": "pt", "kind": "uncertain"},
                    ],
                }
            ]
        }, {}

    monkeypatch.setattr(CodexLanguageClient, "_request", request)
    result, _ = CodexLanguageClient(None).review_lyric_tokens(
        [song], "", "", None, None, None
    )
    assert result["s"]["analyzed_words"] == 5
    assert result["s"]["uncertain_words"] == 2
    assert result["s"]["language"] == "en"
    monkeypatch.setattr(
        CodexLanguageClient,
        "_request",
        lambda *args, **kwargs: ({"items": [{"id": "s", "segments": []}]}, {}),
    )
    with pytest.raises(SourceError):
        CodexLanguageClient(None).review_lyric_tokens([song], "", "", None, None, None)
