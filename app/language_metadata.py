"""Idioma declarado nas obras ligadas a uma gravação MusicBrainz."""

import re
from lingua import Language

from app.evidence import SourceError

METADATA_LANGUAGE_VERSION = "work-language-2"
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
    unsafe = False
    performances = [
        r for r in relations if isinstance(r, dict) and r.get("type") == "performance"
    ]
    for relation in performances:
        work = relation.get("work")
        if not isinstance(work, dict):
            missing = unsafe = True
            continue
        identity = work.get("id", "")
        if not isinstance(identity, str) or not re.fullmatch(
            r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", identity
        ):
            missing = unsafe = True
            continue
        works.add(identity)
        translated = translated or "translated" in relation.get("attributes", [])
        raw_attributes = relation.get("attributes", [])
        if not isinstance(raw_attributes, list) or not all(
            isinstance(x, str) for x in raw_attributes
        ):
            raise SourceError(
                "invalid_response",
                "Atributos da performance MusicBrainz incompatíveis.",
            )
        attributes = set(raw_attributes)
        unsafe = unsafe or bool(attributes & {"instrumental", "partial", "medley"})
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
        if any(
            not isinstance(code, str)
            or code.lower() not in ISO_LANGUAGES
            or code.lower() == "und"
            for code in codes
        ):
            missing = True
        normalized.discard("und")
        if not normalized or "mul" in normalized:
            missing = True
        candidates.update(normalized)
    result = {
        "language_metadata_version": METADATA_LANGUAGE_VERSION,
        "language_metadata_work_ids": sorted(works),
        "language_metadata_candidates": sorted(candidates),
        "language_metadata_translated": translated,
        "language_metadata_unsafe": unsafe,
        "language_metadata_ambiguous": bool(
            translated or unsafe or (candidates and (len(candidates) > 1 or missing))
        ),
        "language_metadata_reason": "Idioma não informado nas obras vinculadas.",
    }
    if (
        performances
        and all("instrumental" in r.get("attributes", []) for r in performances)
        and not translated
        and not any(
            set(r.get("attributes", [])) & {"partial", "medley"} for r in performances
        )
    ):
        result.update(
            language="zxx",
            instrumental=True,
            language_metadata_ambiguous=False,
            language_metadata_reason="Todas as performances da gravação estão explicitamente marcadas como instrumentais.",
        )
        return result
    if (
        works
        and candidates
        and len(candidates) == 1
        and not missing
        and not translated
        and not unsafe
    ):
        result["language"] = next(iter(candidates))
        result["language_metadata_reason"] = (
            "Idioma declarado nas obras vinculadas à gravação; sem consultar áudio ou letra."
        )
    elif result["language_metadata_ambiguous"]:
        result["language_metadata_reason"] = (
            "Obra com tradução, idiomas múltiplos ou informação incompleta; predominância não informada."
        )
    return result
