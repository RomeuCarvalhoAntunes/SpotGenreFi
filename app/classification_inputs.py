"""Entradas canônicas: ordem de respostas e horários de consulta não são critérios."""

import hashlib
import json

from app.domain import validate_date
from app.evidence import fresh
from app.providers import context_tags, recording_tags
from app.taxonomy import REFERENCES, normalize
from app.track_data import recording_key
from app.tag_families import FAMILIES

ENGINE_VERSION = "rules-3"


def digest(value):
    return hashlib.sha256(
        json.dumps(
            value, sort_keys=True, ensure_ascii=False, separators=(",", ":")
        ).encode()
    ).hexdigest()


def catalog_identity(track):
    return digest(
        {
            "recording": recording_key(track),
            "album": track.album,
            "album_id": track.album_id,
        }
    )


def recording_date(evidence, track, as_of):
    dates = []
    for item in evidence:
        value = item.payload.get("recording_date", "")
        if (
            not isinstance(value, str)
            or not value
            or not item.payload.get("matched")
            or not fresh(item, now=as_of, track=track)
        ):
            continue
        try:
            validate_date(value)
        except ValueError:
            continue
        dates.append(
            (
                0 if item.provider == "musicbrainz" else 1,
                value.ljust(10, "0"),
                -len(value),
                item.provider,
                value,
            )
        )
    return min(dates)[-1] if dates else ""


def input_fingerprint(track, evidence, genres, as_of):
    records = []
    for item in evidence:
        if not item.payload.get("matched") or not fresh(item, now=as_of, track=track):
            continue
        payload = item.payload
        records.append(
            {
                "provider": item.provider,
                "scope": payload.get("scope", "recording"),
                "tags": sorted({normalize(tag) for tag in recording_tags(payload)}),
                "context": sorted({normalize(tag) for tag in context_tags(payload)}),
                "language": payload.get("language", "und"),
                "soundtrack": payload.get("soundtrack") is True,
                "conflict": bool(payload.get("conflict")),
            }
        )
    return digest(
        {
            "engine": ENGINE_VERSION,
            "tag_families": FAMILIES,
            "identity": catalog_identity(track),
            "manual_language": track.manual_language,
            "manual_date": track.manual_date,
            "recording_date": recording_date(evidence, track, as_of),
            "sources": sorted(
                records, key=lambda item: json.dumps(item, sort_keys=True)
            ),
            "genres": [
                {
                    "id": key,
                    "languages": sorted(set(item.languages)),
                    "aliases": sorted({normalize(alias) for alias in item.aliases}),
                    "parents": sorted(set(item.parents)),
                    "dominant": item.dominant,
                    "archived": item.archived,
                }
                for key, item in sorted(genres.items())
            ],
            "references": sorted(
                REFERENCES, key=lambda item: json.dumps(item, sort_keys=True)
            ),
        }
    )
