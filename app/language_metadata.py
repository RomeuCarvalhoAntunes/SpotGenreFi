"""Idioma declarado nas obras ligadas a uma gravação MusicBrainz."""

import re
from lingua import Language

from app.evidence import SourceError

METADATA_LANGUAGE_VERSION = "work-language-1"
ISO_LANGUAGES = {
    language.iso_code_639_3.name.lower(): language.iso_code_639_1.name.lower()
    for language in Language.all()
    if language.iso_code_639_1 is not None and language.iso_code_639_3 is not None
}
ISO_LANGUAGES.update({code: code for code in ISO_LANGUAGES.values()})
ISO_LANGUAGES.update(
    {
        "fre": "fr",
        "ger": "de",
        "dut": "nl",
        "rum": "ro",
        "zxx": "zxx",
        "mul": "mul",
        "und": "und",
    }
)


def work_language_payload(recording):
    relations = recording.get("relations", [])
    if not isinstance(relations, list):
        raise SourceError(
            "invalid_response", "MusicBrainz devolveu vínculos de obra incompatíveis."
        )
    works, candidates, missing, translated = set(), set(), False, False
    performances = [
        r
        for r in relations
        if isinstance(r, dict)
        and r.get("type") == "performance"
        and isinstance(r.get("work"), dict)
    ]
    for relation in performances:
        work = relation["work"]
        identity = work.get("id", "")
        if not isinstance(identity, str) or not re.fullmatch(
            r"[0-9a-fA-F-]{36}", identity
        ):
            missing = True
            continue
        works.add(identity)
        translated = translated or "translated" in relation.get("attributes", [])
        codes = work.get("languages") or (
            [work["language"]] if work.get("language") else []
        )
        if not isinstance(codes, list):
            raise SourceError(
                "invalid_response",
                "MusicBrainz devolveu idiomas de obra incompatíveis.",
            )
        normalized = {
            ISO_LANGUAGES[code.lower()]
            for code in codes
            if isinstance(code, str) and code.lower() in ISO_LANGUAGES
        }
        normalized.discard("und")
        if not normalized or "mul" in normalized:
            missing = True
        candidates.update(normalized)
    result = {
        "language_metadata_version": METADATA_LANGUAGE_VERSION,
        "language_metadata_work_ids": sorted(works),
        "language_metadata_candidates": sorted(candidates),
        "language_metadata_ambiguous": bool(
            translated or (candidates and (len(candidates) > 1 or missing))
        ),
        "language_metadata_reason": "Idioma não informado nas obras vinculadas.",
    }
    if works and candidates and len(candidates) == 1 and not missing and not translated:
        result["language"] = next(iter(candidates))
        result["language_metadata_reason"] = (
            "Idioma declarado nas obras vinculadas à gravação; sem consultar áudio ou letra."
        )
    elif result["language_metadata_ambiguous"]:
        result["language_metadata_reason"] = (
            "Obra com tradução, idiomas múltiplos ou informação incompleta; predominância não informada."
        )
    return result
