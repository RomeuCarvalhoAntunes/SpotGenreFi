"""Identificação direta por IDs da gravação; independente do MusicBrainz."""

from copy import deepcopy
import re

from sqlalchemy import select

from app.evidence import SourceError, fresh
from app.language_decisions import unresolved_query
from app.models import Evidence
from app.wikidata_languages import (
    BATCH_SIZE,
    keys_hash,
    language_payload,
    parse_languages,
    lookup_keys,
)
from app.catalog_sources import valid_mbid

DIRECT_PROVIDER = "wikidata_direct"
DIRECT_VERSION = "wikidata-direct-1"


def direct_keys(track, musicbrainz=None):
    if track.local or track.uri.startswith("spotify:local:"):
        return []
    keys = []
    match = re.fullmatch(r"spotify:track:([A-Za-z0-9]{22})", track.uri or "")
    if match:
        keys.append(("spotify", match[1]))
    if re.fullmatch(r"[A-Za-z]{2}[A-Za-z0-9]{3}[0-9]{7}", track.isrc or ""):
        keys.append(("isrc", track.isrc.upper()))
    return list(dict.fromkeys(keys + lookup_keys(track, musicbrainz))) if keys else []


def direct_pending(session):
    saved = {
        x.track_uri: x
        for x in session.scalars(
            select(Evidence).where(Evidence.provider == DIRECT_PROVIDER)
        )
    }
    mb = {
        x.track_uri: x
        for x in session.scalars(
            select(Evidence).where(Evidence.provider == "musicbrainz")
        )
    }
    return [
        track
        for track in session.scalars(unresolved_query())
        if (
            (keys := direct_keys(track, mb.get(track.uri)))
            and not (
                (item := saved.get(track.uri))
                and fresh(item, track=track)
                and item.payload.get("wikidata_direct_version") == DIRECT_VERSION
                and item.payload.get("wikidata_keys_hash") == keys_hash(keys)
            )
        )
    ]


def direct_query(identities):
    keys = sorted(set(identities))
    if (
        not keys
        or len(keys) > BATCH_SIZE
        or any(
            not (
                (kind == "spotify" and re.fullmatch(r"[A-Za-z0-9]{22}", identity))
                or (
                    kind == "isrc"
                    and re.fullmatch(r"[A-Z]{2}[A-Z0-9]{3}[0-9]{7}", identity)
                )
                or (kind in {"recording", "work"} and valid_mbid(identity))
            )
            for kind, identity in keys
        )
    ):
        raise ValueError("Identificadores diretos Wikidata inválidos.")
    branches = []
    for kind, prop in (
        ("spotify", "P2207"),
        ("isrc", "P1243"),
        ("recording", "P4404"),
        ("work", "P435"),
    ):
        values = " ".join(
            f'("{kind}" "{identity}")' for k, identity in keys if k == kind
        )
        if values:
            branches.append(
                "{ VALUES (?kind ?identifier) { "
                + values
                + " } ?item p:"
                + prop
                + " ?identityStatement . ?identityStatement ps:"
                + prop
                + " ?identifier . }"
            )
    return (
        "SELECT DISTINCT ?kind ?identifier ?item ?code ?part ?qualifiedIdentity WHERE { "
        + " UNION ".join(branches)
        + " "
        + "FILTER NOT EXISTS { ?identityStatement wikibase:rank wikibase:DeprecatedRank } "
        "OPTIONAL { { " + " UNION ".join(branches) + " } "
        "?identityStatement ?qualifier ?qualifierValue . "
        "FILTER(STRSTARTS(STR(?qualifier), 'http://www.wikidata.org/prop/qualifier/')) } "
        "BIND(BOUND(?qualifier) AS ?qualifiedIdentity) "
        "?item p:P407 ?statement . ?statement ps:P407 ?language . "
        "FILTER NOT EXISTS { ?statement wikibase:rank wikibase:DeprecatedRank } "
        "OPTIONAL { ?language wdt:P218 ?code . } "
        "OPTIONAL { ?statement pq:P518 ?part . } } LIMIT 1000"
    )


def parse_direct_languages(data, identities):
    result = deepcopy(data)
    rows = (
        result.get("results", {}).get("bindings")
        if isinstance(result, dict) and isinstance(result.get("results"), dict)
        else None
    )
    if not isinstance(rows, list):
        raise SourceError("invalid_response", "Resposta Wikidata direta incompatível.")
    for row in rows:
        flag = (
            row.get("qualifiedIdentity", {}).get("value")
            if isinstance(row, dict)
            else None
        )
        if flag not in {"true", "false", "1", "0"}:
            raise SourceError(
                "invalid_response", "Escopo da identidade Wikidata não informado."
            )
        if flag in {"true", "1"}:
            row["code"] = {"type": "literal", "value": "und"}
    return parse_languages(result, identities)


def direct_payload(keys, results):
    result = language_payload(keys, results)
    result.update(
        wikidata_direct_version=DIRECT_VERSION,
        identity_method="exact_track_identifiers",
        wikidata_identifier_types=sorted({kind for kind, _ in keys}),
    )
    if result.get("language"):
        result["reason"] = (
            "Idioma explicitamente declarado no Wikidata; correspondência exata pelos identificadores da faixa, sem qualificadores de versão."
        )
    elif result.get("conflict"):
        result["reason"] = (
            "Idioma, versão ou escopo divergente no Wikidata; requer outra evidência."
        )
    return result
