"""Decisões explicáveis e específicas da faixa, com revisão de ambiguidades."""

from dataclasses import dataclass, field
from datetime import datetime, timezone
import re

from app.domain import eligible
from app.evidence import fresh
from app.providers import recording_tags, context_tags
from app.taxonomy import REFERENCES, normalize
from app.review_reasons import CONTEXT_REASON
from app.tag_families import family_candidates
from app.tag_policy import genre_terms
from app.language_resolution import resolve_language


@dataclass
class Decision:
    status: str
    language: str
    genre_id: str | None = None
    candidates: list[str] = field(default_factory=list)
    reason: str = ""


def classify(
    track, evidence, genres, *, as_of=None, tag_mappings=(), language_result=None
):
    as_of = as_of or datetime.now(timezone.utc)
    active = {key: item for key, item in genres.items() if not item.archived}
    textual_reference = None
    for reference in REFERENCES:
        if reference["genre"] not in active:
            continue
        if reference.get("uri") == track.uri:
            return Decision(
                "confirmed",
                reference["language"],
                reference["genre"],
                [reference["genre"]],
                "Faixa identificada pela URI confirmada por você na especificação.",
            )
        title = re.sub(r"[^a-z0-9]+", " ", normalize(track.title)).strip()
        artists = {normalize(item["name"]) for item in track.artists}
        if (
            title == normalize(reference.get("title", ""))
            and normalize(reference.get("artist", "")) in artists
        ):
            textual_reference = reference
    valid_items = [
        item
        for item in evidence
        if fresh(item, now=as_of, track=track) and item.payload.get("matched")
    ]
    payloads = [item.payload for item in valid_items]
    language_result = language_result or resolve_language(
        track, valid_items, as_of=as_of
    )
    language = language_result.language
    soundtrack = any(item.get("soundtrack") is True for item in payloads)
    if soundtrack and "soundtrack" in active:
        return Decision(
            "automatic",
            language,
            "soundtrack",
            ["soundtrack"],
            "Álbum identificado explicitamente como trilha de filme, série ou jogo.",
        )
    if textual_reference:
        return Decision(
            "suggested",
            textual_reference["language"],
            candidates=[textual_reference["genre"]],
            reason="Referência editorial fornecida por você. Confirme a gravação desta entrada do catálogo.",
        )
    if language_result.conflict and not track.manual_language:
        return Decision(
            "suggested",
            "und",
            reason="As evidências de idioma são divergentes ou não informam predominância segura.",
        )
    if any(item.get("conflict") for item in payloads):
        return Decision(
            "suggested", language, reason="Evidências conflitantes sobre a gravação."
        )
    mapped, mapped_suggestions, mapped_unsupported, suppressed = (
        set(),
        set(),
        set(),
        set(),
    )
    if tag_mappings:
        from app.tag_mapping import mapping_candidates

        mapped, mapped_suggestions, mapped_unsupported, suppressed = mapping_candidates(
            track,
            evidence,
            active,
            tag_mappings,
            as_of,
            language=language,
        )
    tags = {
        normalize(tag)
        for item in valid_items
        for tag in recording_tags(item.payload)
        if not (
            item.provider == "lastfm"
            and item.payload.get("scope") == "recording"
            and normalize(tag) in suppressed
        )
    }
    tags = genre_terms(tags)
    album_tags = genre_terms(tag for item in payloads for tag in context_tags(item))
    if "pagode baiano" in tags:
        return Decision(
            "suggested",
            language,
            candidates=[key for key in ("pagode", "axe") if key in active],
            reason="Pagode baiano requer sua definição editorial.",
        )
    candidates = set(mapped)
    unsupported = set(mapped_unsupported)
    contextual = {
        genre.id
        for genre in active.values()
        if {normalize(alias) for alias in genre.aliases} & album_tags
        and (eligible(genre, language) or language in ("und", "mul", "pt"))
    }
    for genre_id in list(contextual):
        contextual.difference_update(active[genre_id].parents)
    for genre in active.values():
        if {normalize(alias) for alias in genre.aliases} & tags:
            if eligible(genre, language):
                candidates.add(genre.id)
            else:
                unsupported.add(genre.id)
    family_direct, family_context, family_unsupported = family_candidates(
        valid_items, active, language, suppressed=suppressed
    )
    candidates.update(family_direct)
    contextual.update(family_context)
    unsupported.update(family_unsupported)
    if language == "es" and "latina" in active:
        return Decision(
            "automatic",
            language,
            "latina",
            ["latina"],
            "O idioma predominante informado para a faixa é espanhol.",
        )
    if language == "zxx":
        electronic = {"eletronica-int", "dubstep", "trance", "dance-int"} & candidates
        candidates = electronic or ({"instrumental"} & active.keys())
    # A variação específica prevalece sobre os gêneros de origem declarados.
    for genre_id in list(candidates):
        candidates.difference_update(active[genre_id].parents)
    if "piseiro" in candidates:
        candidates.discard("forro")
    if "pagode" in candidates:
        candidates.discard("samba")
    if language in ("und", "mul", "pt"):
        return Decision(
            "suggested",
            language,
            candidates=sorted(
                candidates | unsupported | contextual | mapped_suggestions
            ),
            reason="Confirme o idioma predominante e, para português, a variante brasileira.",
        )
    if mapped_suggestions - candidates:
        return Decision(
            "suggested",
            language,
            candidates=sorted(candidates | mapped_suggestions | contextual),
            reason="Correspondência de tag preparada como sugestão; confira o gênero da faixa.",
        )
    if len(candidates) == 1:
        selected = next(iter(candidates))
        return Decision(
            "automatic",
            language,
            selected,
            [selected],
            "Evidência específica da faixa corresponde a um único perfil aprovado.",
        )
    if len(candidates) > 1:
        return Decision(
            "suggested",
            language,
            candidates=sorted(candidates),
            reason="Mais de uma classificação é sustentada pelas evidências.",
        )
    return Decision(
        "suggested",
        language,
        candidates=sorted(unsupported | contextual),
        reason=(
            CONTEXT_REASON
            if contextual
            else "Faltam evidências específicas de um gênero elegível para esta faixa."
        ),
    )
