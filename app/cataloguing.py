"""Catalogação local e identificação da revisão; sem consultas externas."""

from collections import defaultdict
import hashlib
import json

from sqlalchemy import case, func, select

from app.classifier import classify
from app.db import revision
from app.domain import ACCEPTED, validate_date
from app.evidence import fresh
from app.models import Evidence, Genre, Track, utcnow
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


def classify_track(session, track, evidence, genres, taxonomy_revision=None):
    previous = (
        track.status,
        track.language,
        track.genre_id,
        track.suggestions,
        track.reason,
        track.recording_date,
        track.classification_revision,
    )
    track.recording_date = ""
    for item in evidence:
        value = item.payload.get("recording_date", "")
        if fresh(item, track=track) and item.payload.get("matched") and value:
            try:
                validate_date(value)
                track.recording_date = value
            except ValueError:
                pass
    if track.status == "confirmed":
        return previous[5] != track.recording_date
    decision = classify(track, evidence, genres)
    track.status, track.language, track.genre_id = (
        decision.status,
        decision.language,
        decision.genre_id,
    )
    track.suggestions, track.reason = decision.candidates, decision.reason
    track.classification_revision = (
        taxonomy_revision
        if taxonomy_revision is not None
        else revision(session)["taxonomy"]
    )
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


def classify_saved(session, query):
    tracks = list(session.scalars(query))
    if not tracks:
        return {"evaluated": 0, "changed": 0, "confirmed_preserved": 0}
    evidence = defaultdict(list)
    uris = {track.uri for track in tracks}
    for item in session.scalars(select(Evidence)):
        if item.track_uri in uris:
            evidence[item.track_uri].append(item)
    genres = {item.id: item for item in session.scalars(select(Genre))}
    version = revision(session)["taxonomy"]
    preserved = sum(track.status == "confirmed" for track in tracks)
    changed = sum(
        classify_track(session, track, evidence[track.uri], genres, version)
        for track in tracks
    )
    return {
        "evaluated": len(tracks),
        "changed": changed,
        "confirmed_preserved": preserved,
    }
