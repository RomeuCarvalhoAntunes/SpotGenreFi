from app.language_detection import analyze_lyrics, LANGUAGE_ANALYSIS_VERSION

TEXTS = {
    "en": "The morning light is shining through the window. We walk beside the river and remember all the things we used to say. I will be here when you return to find your way home again.",
    "pt": "Hoje eu acordei pensando nas pessoas que amo. A vida tem caminhos diferentes e cada dia traz uma nova história. Quero estar perto de você quando a chuva terminar e o sol voltar a brilhar.",
    "es": "Esta noche quiero caminar contigo por las calles de nuestra ciudad. Las estrellas nos recuerdan todos los momentos que vivimos juntos. Siempre voy a estar aquí para escuchar tus palabras y compartir nuestros sueños.",
}


def test_monolingual_texts_are_not_fragmented_into_spurious_languages():
    for expected, text in TEXTS.items():
        result = analyze_lyrics(text + " " + text)
        assert result["language"] == expected
        assert result["dominant_share"] == 1
        assert result["language_analysis_version"] == LANGUAGE_ANALYSIS_VERSION
        assert set(result["languages"]) == {expected}
        assert "lyrics" not in result and "text" not in result


def test_majority_language_and_balanced_blocks_are_distinct_and_deterministic():
    pt = " ".join(((TEXTS["pt"] + " ") * 3).split()[:40])
    en = " ".join(((TEXTS["en"] + " ") * 3).split()[:40])
    balanced = analyze_lyrics(pt + " " + en)
    assert balanced["language"] == "mul" and balanced["dominant_share"] == 0.5
    dominant = analyze_lyrics(pt + " " + en + " " + pt)
    assert dominant["language"] == "pt" and dominant["dominant_share"] == 0.667
    assert all(analyze_lyrics(pt + " " + en + " " + pt) == dominant for _ in range(5))


def test_timestamps_short_and_repetitive_text_do_not_invent_an_instrumental():
    assert (
        analyze_lyrics("[00:01.00][Chorus] " + (TEXTS["es"] + " ") * 2)["language"]
        == "es"
    )
    for text in ("", "hello world", "la " * 100, "[01:00.00] ah oh"):
        result = analyze_lyrics(text)
        assert result["language"] == "und"
        assert not result.get("instrumental")
