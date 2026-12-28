"""Resolução determinística do idioma por dados da faixa, sem áudio ou letra."""

from dataclasses import dataclass

from app.evidence import fresh
from app.language_detection import LANGUAGE_ANALYSIS_VERSION
from app.providers import PROVIDER_NAMES
from app.taxonomy import normalize
from app.domain import LANGUAGES

LANGUAGE_TAGS = {
    "english": "en",
    "english lyrics": "en",
    "in english": "en",
    "spanish": "es",
    "espanhol": "es",
    "espanol": "es",
    "spanish lyrics": "es",
    "portuguese": "pt",
    "portugues": "pt",
    "portuguese lyrics": "pt",
    "brazilian portuguese": "pt-BR",
    "portugues brasileiro": "pt-BR",
    "pt-br": "pt-BR",
    "french lyrics": "fr",
    "in french": "fr",
    "japanese lyrics": "ja",
}
BRAZIL_TAGS = frozenset(
    {
        "brazilian",
        "brazil",
        "brasil",
        "brasileiro",
        "brasileira",
        "musica brasileira",
        "brazilian music",
        "brazilian country",
        "brazilian rock",
        "brazilian funk",
        "brazilian pop",
        "brazilian rap",
        "brazilian reggae",
        "rock brasileiro",
        "funk brasileiro",
        "rap brasileiro",
        "reggae brasileiro",
    }
)
LANGUAGE_RULES = {
    "version": "metadata-language-1",
    "language_tags": LANGUAGE_TAGS,
    "brazil_tags": sorted(BRAZIL_TAGS),
    "country_tag_fallback": "pt-BR",
}


@dataclass(frozen=True)
class LanguageResolution:
    language: str
    candidates: tuple[str, ...]
    origin: str
    inferred: bool = False
    conflict: bool = False


def resolve_language(track, evidence, *, as_of=None, strict=False):
    if track.manual_language:
        return LanguageResolution(
            track.manual_language, (track.manual_language,), "Confirmado por você"
        )
    # Uma recontagem completa da letra original substitui os antigos blocos de
    # 40 palavras e tags que não medem predominância; confirmações manuais vêm antes.
    from app.lyric_review import trusted_review

    reviewed = trusted_review(track, evidence)
    from app.artist_language import fallback_resolution

    artist_fallback = fallback_resolution(track, evidence)
    if reviewed and reviewed.payload["language"] != "und":
        code = reviewed.payload["language"]
        if code == "mul" and artist_fallback:
            return artist_fallback
        return LanguageResolution(
            code,
            (code,),
            "Idioma dominante por palavras da letra · revisão semântica ChatGPT · LRCLIB",
        )
    values, origins, brazil = set(), set(), set()
    personal_match = False
    genius_candidates = set()
    title_inference = None
    mixed = legacy_mixed = metadata_ambiguous = False
    explicit_conflict = False
    for item in evidence:
        if item.provider == "title_language":
            if (
                item.payload.get("inferred") is True
                and item.payload.get("matched") is True
                and item.payload.get("rule_version")
                in {
                    "title-language-1",
                    "title-language-2",
                    "title-language-3",
                    "title-language-4",
                }
                and item.payload.get("language") in LANGUAGES
                and item.payload.get("language") not in {"und", "mul"}
                and fresh(item, track=track)
            ):
                title_inference = (
                    item.payload["language"],
                    bool(item.payload.get("after_source_error")),
                )
            continue
        if (
            item.provider == "codex_language"
            and item.payload.get("llm_verified") is not True
            and not (
                item.payload.get("conflict") is True
                and item.payload.get("llm_evidence_checked") is True
            )
        ):
            continue
        payload = item.payload
        legacy_metadata = False
        if not payload.get("matched") or not fresh(item, now=as_of, track=track):
            continue
        if payload.get("scope") in {"artist", "release"}:
            continue
        if item.provider in {"genius_language", "genius_web"}:
            from app.genius_validation import text_verified
            from app.lyric_document import language_code

            if item.provider == "genius_web" and payload.get("conflict"):
                metadata_ambiguous = explicit_conflict = True
                continue
            if item.provider == "genius_language" or not text_verified(payload):
                code = language_code(payload.get("language")) or language_code(
                    payload.get("declared_language")
                )
                if code:
                    genius_candidates.add(code)
                # Não transformar metadado isolado ou texto insuficiente em confirmação.
                continue
        if payload.get("conflict"):
            metadata_ambiguous = True
            explicit_conflict = True
            continue
        if (
            strict
            and item.provider == "lrclib"
            and payload.get("language_analysis_version") != LANGUAGE_ANALYSIS_VERSION
        ):
            legacy_mixed = legacy_mixed or payload.get("language") == "mul"
            continue
        if (
            strict
            and item.provider == "musicbrainz"
            and payload.get("language_metadata_version")
        ):
            from app.language_metadata import METADATA_LANGUAGE_VERSION

            if payload["language_metadata_version"] != METADATA_LANGUAGE_VERSION:
                legacy_metadata = True
        metadata_ambiguous = metadata_ambiguous or bool(
            payload.get("language_metadata_ambiguous")
        )
        language = payload.get("language") if not legacy_metadata else None
        if not isinstance(language, str) or language not in LANGUAGES:
            language = None
        if (
            payload.get("instrumental") is True
            and not payload.get("conflict")
            and language in {None, "und"}
        ):
            language = "zxx"
        if language == "mul":
            if (
                item.provider == "lrclib"
                and payload.get("language_analysis_version")
                != LANGUAGE_ANALYSIS_VERSION
            ):
                legacy_mixed = True
            else:
                mixed = True
        elif language not in {None, "und"}:
            values.add(language)
            provider = PROVIDER_NAMES.get(item.provider, item.provider)
            if payload.get("matching_rule") == "title_primary_artist":
                personal_match = True
                provider = "Regra pessoal · título e artista principal · " + provider
            origins.add(
                (
                    "Instrumental informado pela fonte · "
                    if payload.get("instrumental") is True
                    else "Análise automática da letra · "
                )
                + provider
                if item.provider == "lrclib"
                else provider
                + (
                    " · idioma da obra vinculada"
                    if payload.get("language_metadata_version")
                    else ""
                )
            )
        if payload.get("scope") != "recording" or item.provider not in {
            "lastfm",
            "musicbrainz",
            "listenbrainz",
        }:
            continue
        tags = {
            normalize(tag) for tag in payload.get("tags", []) if isinstance(tag, str)
        }
        explicit = {LANGUAGE_TAGS[tag] for tag in tags if tag in LANGUAGE_TAGS}
        if explicit:
            values.update(explicit)
            origins.add("Tag de idioma da faixa · " + PROVIDER_NAMES[item.provider])
        if tags & BRAZIL_TAGS:
            brazil.add(PROVIDER_NAMES[item.provider])
    # Português geral e variante brasileira são compatíveis; inglês e português
    # ou uma mistura realmente equilibrada continuam exigindo revisão.
    if explicit_conflict:
        return LanguageResolution(
            "und",
            tuple(sorted(values)),
            "A fonte informou evidências de idioma conflitantes",
            conflict=True,
        )
    if strict and legacy_mixed:
        return LanguageResolution(
            "mul",
            ("mul",),
            "Mistura em análise anterior; aguardando reanálise da letra.",
        )
    if {"pt-BR", "pt-PT"} & values:
        values.discard("pt")
    candidates = tuple(sorted(values | ({"mul"} if mixed else set())))
    if len(values) > 1 or (mixed and values):
        return LanguageResolution(
            "und", candidates, "Metadados de idioma divergentes", conflict=True
        )
    if mixed:
        return artist_fallback or LanguageResolution(
            "mul", ("mul",), "Mistura sem idioma dominante informado"
        )
    if values:
        language = next(iter(values))
        if language == "pt" and brazil:
            return LanguageResolution(
                "pt-BR",
                ("pt-BR",),
                " / ".join(sorted(origins))
                + " · variante brasileira pela regra pessoal de tag direta · "
                + ", ".join(sorted(brazil)),
                inferred=True,
            )
        return LanguageResolution(
            language, (language,), " / ".join(sorted(origins)), inferred=personal_match
        )
    if metadata_ambiguous:
        return LanguageResolution(
            "und",
            (),
            "Metadado de obra sem idioma predominante confiável",
            conflict=True,
        )
    if brazil:
        return LanguageResolution(
            "pt-BR",
            ("pt-BR",),
            "Regra pessoal · tag brasileira direta · " + ", ".join(sorted(brazil)),
            inferred=True,
        )
    if legacy_mixed:
        return LanguageResolution(
            "mul", ("mul",), "Análise antiga sem idioma dominante confiável"
        )
    if title_inference:
        return LanguageResolution(
            title_inference[0],
            (title_inference[0],),
            "Regra pessoal · idioma do título"
            + (" · após erro na consulta" if title_inference[1] else ""),
            inferred=True,
        )
    if artist_fallback:
        return artist_fallback
    if genius_candidates:
        return LanguageResolution(
            "und",
            tuple(sorted(genius_candidates)),
            "Idioma sugerido pelo Genius; aguardando conferência pelo texto ou outra evidência da música",
        )
    return LanguageResolution("und", (), "Sem metadado confiável de idioma")
