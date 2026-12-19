"""Catalogação local e identificação da revisão; sem consultas externas."""

from collections import defaultdict
from datetime import datetime, timezone
import hashlib
import json

from sqlalchemy import case, func, select

from app.classifier import classify
from app.classification_inputs import (
    ENGINE_VERSION,
    catalog_identity,
    input_fingerprint,
    recording_date,
)
from app.db import revision
from app.domain import ACCEPTED, eligible
from app.language_resolution import resolve_language
from app.evidence import fresh
from app.models import CatalogDecision, Evidence, Genre, Track, utcnow
from app.track_data import recording_key

from app.review_reasons import CONTEXT_REASON


def review_category(track):
    if track.status in ACCEPTED:
        return "missing"
    if track.language == "und" and not track.suggestions:
        return "missing"
    if track.language in {"und", "pt", "mul"}:
        return "language"
    if track.reason == CONTEXT_REASON:
        return "context"
    if len(track.suggestions or []) > 1:
        return "conflict"
    return "missing"


def review_category_sql():
    return case(
        (Track.status.in_(ACCEPTED), "missing"),
        (
            (Track.language == "und")
            & (func.json_array_length(Track.suggestions) == 0),
            "missing",
        ),
        (Track.language.in_(["und", "pt", "mul"]), "language"),
        (Track.reason == CONTEXT_REASON, "context"),
        (func.json_array_length(Track.suggestions) > 1, "conflict"),
        else_="missing",
    )


def review_token(track):
    """Mudanças de evidência não invalidam uma decisão humana; outra revisão sim."""
    return hashlib.sha256(
        json.dumps(
            {
                "identity": recording_key(track),
                "reviewed_at": track.reviewed_at,
                "manual_language": track.manual_language,
                "manual_date": track.manual_date,
                "confirmed_genre": track.genre_id
                if track.status == "confirmed"
                else None,
            },
            sort_keys=True,
        ).encode()
    ).hexdigest()


def preview_fingerprint(track, evidence):
    data = {
        "review": review_token(track),
        "album": track.album,
        "evidence": sorted(
            [
                {
                    "provider": item.provider,
                    "payload": item.payload,
                    "error": item.error,
                    "fetched_at": item.fetched_at,
                    "fresh": fresh(item, track=track),
                }
                for item in evidence
            ],
            key=lambda item: item["provider"],
        ),
    }
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def classify_track(
    session,
    track,
    evidence,
    genres,
    taxonomy_revision=None,
    *,
    seal=False,
    refresh=False,
    decisions=None,
):
    version = (
        taxonomy_revision
        if taxonomy_revision is not None
        else revision(session)["taxonomy"]
    )
    as_of = datetime.now(timezone.utc)
    saved = (
        decisions.get(track.uri)
        if decisions is not None
        else session.get(CatalogDecision, track.uri)
    )
    previous = (
        track.status,
        track.language,
        track.genre_id,
        track.suggestions,
        track.reason,
        track.recording_date,
        track.classification_revision,
    )
    if track.status == "confirmed":
        track.recording_date = recording_date(evidence, track, as_of)
        return previous[5] != track.recording_date
    if (
        saved
        and not refresh
        and saved.identity == catalog_identity(track)
        and saved.manual_language == track.manual_language
    ):
        for key, value in saved.result.items():
            setattr(track, key, value)
        track.classification_revision = saved.taxonomy_revision
    else:
        track.recording_date = recording_date(evidence, track, as_of)
        decision = classify(track, evidence, genres, as_of=as_of)
        track.status, track.language, track.genre_id = (
            decision.status,
            decision.language,
            decision.genre_id,
        )
        track.suggestions, track.reason = decision.candidates, decision.reason
        track.classification_revision = version
        if seal and decision.status == "automatic":
            fingerprint = input_fingerprint(track, evidence, genres, as_of)
            new_record = (
                saved is None
                or saved.input_hash != fingerprint
                or saved.taxonomy_revision != version
                or saved.engine_version != ENGINE_VERSION
            )
            if saved is None:
                saved = CatalogDecision(track_uri=track.uri)
                session.add(saved)
                if decisions is not None:
                    decisions[track.uri] = saved
            saved.identity = catalog_identity(track)
            saved.input_hash = fingerprint
            saved.engine_version, saved.taxonomy_revision = ENGINE_VERSION, version
            saved.manual_language = track.manual_language
            if new_record:
                saved.created_at = utcnow()
            saved.result = {
                key: getattr(track, key)
                for key in (
                    "status",
                    "language",
                    "genre_id",
                    "suggestions",
                    "reason",
                    "recording_date",
                )
            }
        elif saved is not None:
            session.delete(saved)
            if decisions is not None:
                decisions.pop(track.uri, None)
    current = (
        track.status,
        track.language,
        track.genre_id,
        track.suggestions,
        track.reason,
        track.recording_date,
        track.classification_revision,
    )
    if previous != current:
        track.classified_at = utcnow()
        return True
    return False


def classify_saved(session, query, *, seal=False, refresh=False):
    tracks = list(session.scalars(query))
    if not tracks:
        return {"evaluated": 0, "changed": 0, "confirmed_preserved": 0, "fixed": 0}
    evidence = defaultdict(list)
    uris = {track.uri for track in tracks}
    for item in session.scalars(select(Evidence)):
        if item.track_uri in uris:
            evidence[item.track_uri].append(item)
    genres = {item.id: item for item in session.scalars(select(Genre))}
    version = revision(session)["taxonomy"]
    decisions = {
        item.track_uri: item
        for item in session.scalars(select(CatalogDecision))
        if item.track_uri in uris
    }
    preserved = sum(track.status == "confirmed" for track in tracks)
    changed = sum(
        classify_track(
            session,
            track,
            evidence[track.uri],
            genres,
            version,
            seal=seal,
            refresh=refresh,
            decisions=decisions,
        )
        for track in tracks
    )
    return {
        "evaluated": len(tracks),
        "changed": changed,
        "confirmed_preserved": preserved,
        "fixed": len(decisions) + sum(track.status == "confirmed" for track in tracks),
    }


def refine_catalogued_languages(session, query):
    """Ação explícita de idioma: mantém gênero, datas e confirmações manuais."""
    tracks = list(session.scalars(query))
    if not tracks:
        return 0
    uris = [track.uri for track in tracks]
    genres = {g.id: g for g in session.scalars(select(Genre))}
    decisions = {
        d.track_uri: d
        for d in session.scalars(
            select(CatalogDecision).where(CatalogDecision.track_uri.in_(uris))
        )
    }
    evidence = defaultdict(list)
    for item in session.scalars(select(Evidence).where(Evidence.track_uri.in_(uris))):
        evidence[item.track_uri].append(item)
    count = 0
    for track in tracks:
        saved = decisions.get(track.uri)
        genre = genres.get(track.genre_id)
        if (
            track.status != "automatic"
            or track.manual_language
            or track.language not in {"und", "mul", "pt"}
            or not saved
            or not genre
            or saved.identity != catalog_identity(track)
            or saved.manual_language != track.manual_language
        ):
            continue
        result = resolve_language(track, evidence[track.uri])
        if (
            result.language in {"und", "mul"}
            or result.language == track.language
            or not eligible(genre, result.language)
        ):
            continue
        track.language = result.language
        saved.result = {**saved.result, "language": result.language}
        saved.input_hash = input_fingerprint(
            track, evidence[track.uri], genres, datetime.now(timezone.utc)
        )
        saved.engine_version = ENGINE_VERSION
        saved.created_at = track.classified_at = utcnow()
        count += 1
    return count
