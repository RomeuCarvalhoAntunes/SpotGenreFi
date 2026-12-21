"""Wikidata: identidade por MBID; nunca por nomes ou nacionalidade do artista."""

import hashlib
import json
import re

from app.catalog_sources import valid_mbid
from app.evidence import SourceError, fresh
from app.language_metadata import METADATA_LANGUAGE_VERSION

WIKIDATA_LANGUAGE_VERSION = "wikidata-language-2"
BATCH_SIZE = 50


def lookup_keys(track, musicbrainz):
    if not musicbrainz or not fresh(musicbrainz, track=track):
        return []
    data = musicbrainz.payload
    if not data.get("matched") or not valid_mbid(data.get("recording_id")):
        return []
    keys = [("recording", data["recording_id"])]
    works = data.get("language_metadata_work_ids", [])
    if (
        data.get("language_metadata_version") == METADATA_LANGUAGE_VERSION
        and not data.get("language_metadata_unsafe")
        and not data.get("language_metadata_translated")
        and not data.get("language_metadata_ambiguous")
        and len(works) == 1
        and valid_mbid(works[0])
    ):
        keys.append(("work", works[0]))
    return keys


def keys_hash(keys):
    return hashlib.sha256(json.dumps(sorted(keys)).encode()).hexdigest()


def language_query(identities):
    keys = sorted(set(identities))
    if (
        not keys
        or len(keys) > BATCH_SIZE
        or any(
            kind not in {"recording", "work"} or not valid_mbid(identity)
            for kind, identity in keys
        )
    ):
        raise ValueError("Lote de identificadores Wikidata inválido.")
    branches = []
    for kind, prop in (("recording", "P4404"), ("work", "P435")):
        values = " ".join(
            f'("{kind}" "{identity}")' for k, identity in keys if k == kind
        )
        if values:
            branches.append(
                "{ VALUES (?kind ?identifier) { "
                + values
                + " } ?item wdt:"
                + prop
                + " ?identifier . }"
            )
    return (
        "SELECT DISTINCT ?kind ?identifier ?item ?code ?part WHERE { "
        + " UNION ".join(branches)
        + " "
        + "?item p:P407 ?statement . ?statement ps:P407 ?language . "
        "FILTER NOT EXISTS { ?statement wikibase:rank wikibase:DeprecatedRank } "
        "OPTIONAL { ?language wdt:P218 ?code . } "
        "OPTIONAL { ?statement pq:P518 ?part . } } LIMIT 1000"
    )


def parse_languages(data, identities):
    container = data.get("results") if isinstance(data, dict) else None
    rows = container.get("bindings") if isinstance(container, dict) else None
    if not isinstance(rows, list) or len(rows) >= 1000:
        raise SourceError(
            "invalid_response", "Resposta Wikidata incompleta ou incompatível."
        )
    result = {key: [] for key in identities}
    for row in rows:
        if not isinstance(row, dict):
            raise SourceError("invalid_response", "Resposta Wikidata incompatível.")
        try:
            key = (row["kind"]["value"], row["identifier"]["value"])
            entity = row["item"]["value"]
            code = row.get("code", {}).get("value", "und")
            if "part" in row:
                code = "und"
        except (KeyError, TypeError):
            raise SourceError(
                "invalid_response", "Metadado Wikidata incompleto."
            ) from None
        if not all(isinstance(x, str) for x in (*key, entity, code)):
            raise SourceError("invalid_response", "Campos Wikidata incompatíveis.")
        if key not in result or not re.fullmatch(
            r"https?://www\.wikidata\.org/entity/Q[1-9][0-9]*", entity
        ):
            raise SourceError("invalid_response", "Identidade Wikidata incompatível.")
        result[key].append({"language": code, "entity": entity.rsplit("/", 1)[-1]})
    return result


def language_payload(keys, results):
    from app.domain import LANGUAGES

    rows = [row for key in keys for row in results.get(key, [])]
    codes = {row["language"] for row in rows}
    result = {
        "matched": bool(rows),
        "scope": "recording",
        "wikidata_language_version": WIKIDATA_LANGUAGE_VERSION,
        "wikidata_keys_hash": keys_hash(keys),
        "wikidata_entities": sorted({row["entity"] for row in rows}),
        "language_candidates": sorted(codes),
        "identity_method": "verified_musicbrainz_identifiers",
        "reason": "Sem idioma explícito nos identificadores musicais consultados.",
    }
    if len(codes) == 1 and codes <= (set(LANGUAGES) - {"und", "mul"}):
        result["language"] = next(iter(codes))
        result["reason"] = (
            "Idioma explicitamente declarado no Wikidata; vínculo por identificador MusicBrainz verificado."
        )
    elif codes:
        result["conflict"] = True
        result["reason"] = (
            "Wikidata informa idiomas múltiplos ou não suportados; predominância não determinada."
        )
    return result
