"""Montagem local compartilhada pela simulação e pela sincronização do Spotify."""

from collections import Counter, defaultdict
from dataclasses import dataclass
import re

from app.domain import catalogued, matches, validate_rules
from app.enrichment import version_terms
from app.taxonomy import normalize

SORT_FIELDS = {
    "release_date": "Data de lançamento",
    "title": "Nome da música",
    "artist": "Artista",
    "album": "Álbum",
    "duration": "Duração",
    "liked_at": "Data da curtida",
    "imported_at": "Data de importação",
}
EXCLUSION_LABELS = {
    "scope": "Fora das músicas desta análise",
    "unavailable": "Indisponíveis ou arquivos locais",
    "review": "Classificação pendente, inválida ou desatualizada",
    "rules": "Não atendem às condições de inclusão",
    "excluded": "Atendem às condições de exclusão",
    "duplicate": "Repetições removidas desta seleção",
    "limit": "Fora do limite de músicas",
}


def source_context(origins):
    result = defaultdict(set)
    for origin in origins:
        result[origin.track_uri].add(origin.source_id)
    return result


def source_options(origins):
    names = {origin.source_id: origin.source_name for origin in origins}
    if "liked" in names:
        names["liked"] = "Músicas curtidas"
    return sorted(names.items(), key=lambda pair: normalize(pair[1]))


def validate_definition(rules, genres):
    validate_rules(rules, genres)
    if "catalog_scope" in rules:
        scope = rules["catalog_scope"]
        if not isinstance(scope, dict) or set(scope) not in ({"uris"}, {"sources"}):
            raise ValueError("A seleção de músicas desta playlist é inválida.")
        items = next(iter(scope.values()))
        if (
            not isinstance(items, list)
            or not 1 <= len(items) <= 10000
            or any(
                not isinstance(value, str) or not value.strip() or len(value) > 500
                for value in items
            )
        ):
            raise ValueError(
                "A seleção da playlist aceita de uma a 10.000 músicas ou origens válidas."
            )
    if "exclude" in rules:
        # Uma exclusão vazia jamais deve excluir todo o catálogo.
        validate_rules(rules["exclude"], genres, depth=1)
    if "sort" in rules:
        order = rules["sort"]
        if not isinstance(order, list) or not 1 <= len(order) <= 3:
            raise ValueError("Escolha de um a três critérios de ordenação.")
        seen = set()
        for item in order:
            if (
                not isinstance(item, dict)
                or not isinstance(item.get("field"), str)
                or item["field"] not in SORT_FIELDS
                or item.get("direction") not in ("asc", "desc")
                or item["field"] in seen
            ):
                raise ValueError("Escolha critérios distintos e uma direção válida.")
            seen.add(item["field"])
    if "limit" in rules and (
        type(rules["limit"]) is not int or not 1 <= rules["limit"] <= 10000
    ):
        raise ValueError("O limite da seleção deve ser de 1 a 10000 músicas.")
    if rules.get("deduplicate", "uri") not in ("uri", "isrc"):
        raise ValueError("Escolha como tratar as repetições.")


def sort_tracks(tracks, order=None):
    if order is None:
        # Conserva exatamente a ordem das regras salvas antes do editor ampliado.
        return sorted(
            tracks,
            key=lambda track: (
                track.release_date.ljust(10, "0"),
                track.title.casefold(),
                track.uri,
            ),
            reverse=True,
        )
    selected = sorted(tracks, key=lambda track: track.uri)
    for criterion in reversed(order):
        field = criterion["field"]

        def value(track):
            if field == "release_date":
                return track.release_date.ljust(10, "0") if track.release_date else ""
            if field == "duration":
                return track.duration_ms or 0
            if field == "artist":
                return normalize(track.artist_names)
            raw = getattr(track, field)
            return normalize(raw) if field in ("title", "album") else raw

        known = [track for track in selected if value(track)]
        unknown = [track for track in selected if not value(track)]
        selected = (
            sorted(known, key=value, reverse=criterion["direction"] == "desc") + unknown
        )
    return selected


@dataclass
class Assembly:
    tracks: list
    excluded: dict
    total: int
    duration_ms: int


def assemble(tracks, rules, genres, taxonomy_revision=None, sources=None):
    validate_definition(rules, genres)
    counts = Counter({reason: 0 for reason in EXCLUSION_LABELS})
    selected = []
    total = 0
    scope = rules.get("catalog_scope")
    scope_values = set(next(iter(scope.values()))) if scope else None
    for track in tracks:
        total += 1
        if scope and (
            ("uris" in scope and track.uri not in scope_values)
            or (
                "sources" in scope
                and not scope_values.intersection((sources or {}).get(track.uri, set()))
            )
        ):
            counts["scope"] += 1
        elif not track.playable or track.local:
            counts["unavailable"] += 1
        elif not catalogued(track, genres, taxonomy_revision):
            counts["review"] += 1
        elif not matches(track, rules, genres, sources):
            counts["rules"] += 1
        elif "exclude" in rules and matches(track, rules["exclude"], genres, sources):
            counts["excluded"] += 1
        else:
            selected.append(track)
    result = []
    seen_uris, seen_recordings = set(), set()
    deduplicate_recordings = rules.get("deduplicate") == "isrc"
    for track in sort_tracks(selected, rules.get("sort")):
        isrc = (track.isrc or "").strip().upper()
        recording = (
            (isrc, tuple(sorted(version_terms(track.title))))
            if deduplicate_recordings
            and re.fullmatch(r"[A-Z]{2}[A-Z0-9]{3}\d{7}", isrc)
            else None
        )
        if track.uri in seen_uris or (
            deduplicate_recordings and recording and recording in seen_recordings
        ):
            counts["duplicate"] += 1
            continue
        seen_uris.add(track.uri)
        if recording:
            seen_recordings.add(recording)
        if "limit" in rules and len(result) >= rules["limit"]:
            counts["limit"] += 1
        else:
            result.append(track)
    return Assembly(
        result, dict(counts), total, sum(track.duration_ms or 0 for track in result)
    )
