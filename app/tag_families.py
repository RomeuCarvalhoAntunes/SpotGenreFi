"""Famílias externas aprovadas que cabem nos gêneros pessoais existentes."""

import re

from app.providers import context_tags, recording_tags
from app.taxonomy import normalize

FAMILIES = (
    {
        "id": "metal",
        "name": "Metal",
        "tags": (
            "metal",
            "heavy metal",
            "nu metal",
            "alternative metal",
            "black metal",
            "speed metal",
            "metal rock",
            "rock metal",
        ),
        "targets": ("rock-int", "rock-br"),
    },
)


def family_key(tag):
    # Variações de separadores, sem correspondência parcial ou aproximação de nomes.
    return normalize(re.sub(r"[-_/]+", " ", tag))


def family_for(tag):
    key = family_key(tag)
    return next((family for family in FAMILIES if key in family["tags"]), None)


def family_targets(tag, genres):
    family = family_for(tag)
    if family is None:
        return []
    key = family_key(tag)
    active = [genre for genre in genres.values() if not genre.archived]
    # Um destino específico configurado pelo usuário prevalece sobre o agrupamento.
    explicit = {
        genre.id
        for genre in active
        if any(family_key(alias) == key for alias in genre.aliases)
    }
    category = {
        genre.id
        for genre in active
        if any(family_key(alias) == family["id"] for alias in genre.aliases)
    }
    return sorted(
        explicit
        or category
        or {
            key
            for key in family["targets"]
            if key in genres and not genres[key].archived
        }
    )


def family_candidates(valid_items, genres, language, *, suppressed=()):
    direct, contextual, unsupported = set(), set(), set()
    for item in valid_items:
        if item.provider != "lastfm":
            continue
        scope = item.payload.get("scope")
        if scope == "recording":
            terms = [
                tag
                for tag in recording_tags(item.payload)
                if normalize(tag) not in suppressed
            ]
        elif scope in {"release", "artist"}:
            terms = context_tags(item.payload)
        else:
            continue
        for tag in terms:
            for key in family_targets(tag, genres):
                genre = genres[key]
                allowed = "*" in genre.languages or language in genre.languages
                if scope == "recording":
                    (direct if allowed else unsupported).add(key)
                elif allowed or language in {"und", "mul", "pt"}:
                    contextual.add(key)
    return direct, contextual, unsupported
