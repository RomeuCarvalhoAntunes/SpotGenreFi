from app.language_metadata import METADATA_LANGUAGE_VERSION, work_language_payload

WORK = "00000000-0000-0000-0000-000000000001"


def relation(languages, attributes=()):
    return {
        "type": "performance",
        "attributes": list(attributes),
        "work": {"id": WORK, "languages": languages},
    }


def test_work_language_uses_declared_metadata_without_lyrics():
    result = work_language_payload({"relations": [relation(["por"])]})
    assert result["language"] == "pt"
    assert result["language_metadata_version"] == METADATA_LANGUAGE_VERSION
    assert result["language_metadata_work_ids"] == [WORK]
    assert "lyrics" not in result and not result["language_metadata_ambiguous"]
    assert (
        work_language_payload({"relations": [relation(["zxx"])]})["language"] == "zxx"
    )


def test_translations_missing_and_multiple_languages_are_not_guessed():
    for item in (
        {"relations": []},
        {"relations": [relation([])]},
        {"relations": [relation(["eng", "spa"])]},
        {"relations": [relation(["eng"], ["translated"])]},
    ):
        result = work_language_payload(item)
        assert "language" not in result
        assert result["language_metadata_version"] == METADATA_LANGUAGE_VERSION


def test_artist_country_or_release_language_is_not_a_recording_language():
    result = work_language_payload(
        {
            "country": "BR",
            "language": "por",
            "relations": [{"type": "performance", "artist": {"language": "por"}}],
        }
    )
    assert "language" not in result
