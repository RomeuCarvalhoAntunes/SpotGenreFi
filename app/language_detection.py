"""Idioma dominante por blocos de texto; letras ficam somente na memória."""

from collections import Counter
from functools import lru_cache
import re

LANGUAGE_ANALYSIS_VERSION = "lyrics-3"
BLOCK_WORDS = 40


@lru_cache(maxsize=1)
def language_detector():
    from lingua import LanguageDetectorBuilder

    return LanguageDetectorBuilder.from_all_languages().build()


def analyze_lyrics(text):
    # Remove timestamps LRC e marcações como [Chorus], sem analisar nomes de
    # artistas, país, título ou gênero para decidir o idioma.
    text = re.sub(r"\[[^\]]*\]", " ", text)
    words = re.findall(r"[^\W\d_]+(?:['’\-][^\W\d_]+)*", text, re.UNICODE)
    base = {
        "language_analysis_version": LANGUAGE_ANALYSIS_VERSION,
        "analysis_method": "weighted_text_blocks",
        "analyzed_words": len(words),
    }
    if len(words) < 40:
        return {
            **base,
            "language": "und",
            "reason": "Letra curta para identificação confiável.",
        }
    if len({word.casefold() for word in words}) < 10:
        return {
            **base,
            "language": "und",
            "reason": "Vocabulário insuficiente para identificar o idioma.",
        }
    blocks = [words[i : i + BLOCK_WORDS] for i in range(0, len(words), BLOCK_WORDS)]
    if len(blocks) > 1 and len(blocks[-1]) < 8:
        blocks[-2].extend(blocks.pop())
    counts, weighted_confidence = Counter(), 0.0
    for block in blocks:
        ranked = language_detector().compute_language_confidence_values(" ".join(block))
        if (
            not ranked
            or ranked[0].value < 0.95
            or ranked[0].value - ranked[1].value < 0.20
        ):
            continue
        language = ranked[0].language.iso_code_639_1.name.lower()
        counts[language] += len(block)
        weighted_confidence += ranked[0].value * len(block)
    winner, count = (
        sorted(counts.items(), key=lambda item: (-item[1], item[0]))[0]
        if counts
        else ("und", 0)
    )
    share = count / len(words)
    language = winner if share > 0.5 else "mul" if len(counts) > 1 else "und"
    return {
        **base,
        "language": language,
        "languages": dict(sorted(counts.items())),
        "dominant_share": round(share, 3),
        "detector_confidence": (
            round(weighted_confidence / sum(counts.values()), 3) if counts else 0
        ),
        "unresolved_words": len(words) - sum(counts.values()),
        "analysis_blocks": len(blocks),
        "reason": (
            "Idioma dominante por blocos da letra; português ainda exige confirmação da variante."
            if language not in {"mul", "und"}
            else "Sem maioria segura entre os blocos da letra; requer revisão."
        ),
    }
