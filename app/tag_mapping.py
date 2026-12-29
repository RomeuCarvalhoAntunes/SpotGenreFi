"""Inventário e rascunhos de correspondências; sem consultas externas."""

from collections import defaultdict
from functools import lru_cache
import json
from pathlib import Path

from app.domain import LANGUAGES, eligible
from app.evidence import fresh
from app.providers import context_tags, recording_tags
from app.taxonomy import normalize
from app.tag_families import family_for, family_targets
from app.tag_policy import tag_use, metadata_use, TAG_USES

DRAFT_KEY = "lastfm_tag_drafts"
MODES = {
    "automatic": "Automática se houver resultado único",
    "suggest": "Somente sugestão",
    "ignore": "Ignorar esta tag",
}
STATES = {
    "all": "Todas",
    "unmapped": "Sem correspondência",
    "researched": "Com pesquisa",
    "draft": "Com rascunho",
    "existing": "Critério existente",
    "family": "Família ativa",
}


@lru_cache(maxsize=1)
def research():
    path = (
        Path(__file__).resolve().parent.parent / "docs" / "lastfm-tag-candidates.json"
    )
    return json.loads(path.read_text())


def researched_tags():
    data = research()
    return {
        normalize(tag): {
            **group,
            "references": [data["sources"][key] for key in group["sources"]],
        }
        for group in data["groups"]
        for tag in group["tags"]
    }


def inventory(tracks, evidence, genres, drafts, *, as_of=None):
    tracks = {track.uri: track for track in tracks}
    rows = {}
    for item in evidence:
        track = tracks.get(item.track_uri)
        if (
            item.provider != "lastfm"
            or track is None
            or not item.payload.get("matched")
            or not fresh(item, now=as_of, track=track)
        ):
            continue
        scope = item.payload.get("scope")
        if scope == "recording":
            tags = recording_tags(item.payload)
        elif scope in {"release", "artist"}:
            tags = context_tags(item.payload)
        else:
            continue
        for tag in {normalize(tag) for tag in tags}:
            row = rows.setdefault(
                tag, {"tag": tag, "recording": set(), "release": set(), "artist": set()}
            )
            row[scope].add(track.uri)
    for tag in drafts:
        rows.setdefault(
            tag, {"tag": tag, "recording": set(), "release": set(), "artist": set()}
        )
    proposals = researched_tags()
    aliases = defaultdict(list)
    for genre in sorted(genres.values(), key=lambda item: item.id):
        if not genre.archived:
            for alias in {normalize(alias) for alias in genre.aliases}:
                aliases[alias].append(genre.id)
    for tag, row in rows.items():
        row["research"] = proposals.get(tag)
        row["draft"] = drafts.get(tag)
        row["existing"] = aliases[tag]
        row["family"] = family_for(tag)
        row["family_targets"] = family_targets(tag, genres)
        row["use"] = tag_use(
            tag,
            existing=row["existing"],
            family=row["family_targets"],
            proposal=row["research"],
            draft=row["draft"],
        )
        row["use_label"] = TAG_USES[row["use"]]
        row["state"] = (
            "draft"
            if row["draft"]
            else (
                "existing"
                if row["existing"]
                else (
                    "family"
                    if row["family_targets"]
                    else "researched" if row["research"] else "unmapped"
                )
            )
        )
    return rows


def default_rule(tag, row, genres):
    if row and row["draft"]:
        return {**row["draft"], "tag": tag}
    proposal = row["research"] if row else researched_tags().get(tag)
    targets = (
        row["existing"]
        if row and row["existing"]
        else (
            row["family_targets"]
            if row and row["family_targets"]
            else proposal.get("genre_targets", []) if proposal else []
        )
    )
    targets = [key for key in targets if key in genres and not genres[key].archived]
    if metadata_use(tag):
        targets = []
    approved = proposal.get("language_rules", []) if proposal else []
    return {
        "tag": tag,
        "mode": (
            "ignore"
            if metadata_use(tag)
            else (
                "automatic"
                if approved or (row and row["family_targets"])
                else "suggest"
            )
        ),
        "genre_ids": targets,
        "languages": sorted({item["language"] for item in approved}),
        "note": proposal["note"] if proposal else "",
        "revision": 0,
    }


def validate_rule(rule, genres):
    if not isinstance(rule, dict):
        raise ValueError("Correspondência inválida.")
    tag = rule.get("tag", "")
    if not isinstance(tag, str) or not tag.strip() or len(tag) > 200:
        raise ValueError("Informe uma tag de até 200 caracteres.")
    if not isinstance(rule.get("mode"), str) or rule.get("mode") not in MODES:
        raise ValueError("Selecione o tratamento da tag.")
    ids, languages = rule.get("genre_ids"), rule.get("languages")
    if (
        not isinstance(ids, list)
        or len(ids) > 50
        or any(
            not isinstance(key, str) or key not in genres or genres[key].archived
            for key in ids
        )
    ):
        raise ValueError("Selecione gêneros ativos.")
    if not isinstance(languages, list) or any(
        not isinstance(code, str)
        or code not in LANGUAGES
        or code in {"und", "mul", "pt"}
        for code in languages
    ):
        raise ValueError("Use idiomas definidos nas condições.")
    if rule["mode"] != "ignore" and metadata_use(tag):
        raise ValueError(
            "Esta tag descreve idioma, origem, época ou contexto. Não pode definir um gênero; o dado original permanece salvo."
        )
    if rule["mode"] == "automatic":
        if not ids:
            raise ValueError("A classificação automática exige um gênero de destino.")
        if {"soundtrack", "instrumental"} & set(ids):
            raise ValueError(
                "Tags isoladas não confirmam trilha sonora nem ausência de letra. Use somente sugestão."
            )
    if (
        any(not any(eligible(genres[key], code) for key in ids) for code in languages)
        and rule["mode"] != "ignore"
    ):
        raise ValueError(
            "Os idiomas selecionados precisam ser elegíveis para algum destino."
        )
    if not isinstance(rule.get("note", ""), str) or len(rule.get("note", "")) > 1000:
        raise ValueError("A observação aceita até 1000 caracteres.")
    return {
        "tag": normalize(tag),
        "mode": rule["mode"],
        "genre_ids": sorted(set(ids)),
        "languages": sorted(set(languages)),
        "note": rule.get("note", "").strip(),
    }


def mapping_candidates(track, evidence, genres, rules, as_of, *, language=None):
    """Usado apenas na simulação; decisões salvas e regras ativas não são alteradas."""
    direct = {
        normalize(tag)
        for item in evidence
        if item.provider == "lastfm"
        and item.payload.get("scope") == "recording"
        and item.payload.get("matched")
        and fresh(item, now=as_of, track=track)
        for tag in recording_tags(item.payload)
    }
    automatic, suggested, unsupported, suppressed = set(), set(), set(), set()
    language = language or track.language
    for rule in rules:
        if rule["tag"] not in direct:
            continue
        suppressed.add(rule["tag"])
        if rule["mode"] == "ignore" or metadata_use(rule["tag"]):
            continue
        for key in rule["genre_ids"]:
            genre = genres.get(key)
            if genre is None or genre.archived:
                continue
            if not eligible(genre, language) or (
                rule["languages"] and language not in rule["languages"]
            ):
                if language in {"und", "mul", "pt"}:
                    unsupported.add(key)
                continue
            (automatic if rule["mode"] == "automatic" else suggested).add(key)
    return automatic, suggested, unsupported, suppressed
