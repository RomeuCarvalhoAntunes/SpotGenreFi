"""Confirmação explícita da variante brasileira com prévia versionada."""

from types import SimpleNamespace
import uuid

from fastapi import APIRouter, Request
from starlette.concurrency import run_in_threadpool
from sqlalchemy import func, select

from app.classifier import classify
from app.db import bump, revision
from app.models import Evidence, Genre, Preview, Track, utcnow
from app.cataloguing import preview_fingerprint


def portuguese_query():
    return (
        select(Track)
        .where(Track.language == "pt", Track.status != "confirmed")
        .order_by(Track.title, Track.uri)
    )


def language_changes(session, uris):
    tracks = list(session.scalars(portuguese_query().where(Track.uri.in_(uris))))
    if not uris or {track.uri for track in tracks} != set(uris):
        raise ValueError(
            "A seleção mudou ou contém faixas fora da fila de português. Prepare uma nova prévia."
        )
    genres = {genre.id: genre for genre in session.scalars(select(Genre))}
    changes = []
    for track in tracks:
        candidate = SimpleNamespace(
            uri=track.uri,
            title=track.title,
            artists=track.artists,
            manual_language="pt-BR",
            isrc=track.isrc,
            duration_ms=track.duration_ms,
            album=track.album,
        )
        evidence = list(
            session.scalars(select(Evidence).where(Evidence.track_uri == track.uri))
        )
        decision = classify(candidate, evidence, genres)
        changes.append((track, decision))
    return changes


def review_routes(service, render, redirect):
    router, db = APIRouter(), service.db

    @router.get("/review/portuguese")
    def queue(request: Request, page: int = 1):
        page = max(1, page)
        with db.session() as session:
            total = session.scalar(
                select(func.count()).select_from(portuguese_query().subquery())
            )
            tracks = list(
                session.scalars(portuguese_query().offset((page - 1) * 100).limit(100))
            )
        return render(
            request,
            "portuguese.html",
            tracks=tracks,
            total=total,
            page=page,
            preview=None,
        )

    @router.post("/review/portuguese/preview")
    async def preview(request: Request):
        form = await request.form()

        def prepare():
            with service.reviewing(), db.session() as session:
                uris = (
                    [track.uri for track in session.scalars(portuguese_query())]
                    if form.get("all") == "1"
                    else list(set(form.getlist("uris")))
                )
                changes = language_changes(session, uris)
                item = Preview(
                    id=uuid.uuid4().hex,
                    kind="language",
                    revision=revision(session)["number"],
                    payload={
                        "uris": uris,
                        "taxonomy": revision(session)["taxonomy"],
                        "fingerprints": {
                            track.uri: fingerprint(session, track)
                            for track, _ in changes
                        },
                        "changes": [
                            {
                                "uri": track.uri,
                                "title": track.title,
                                "genre_id": decision.genre_id,
                                "status": decision.status,
                            }
                            for track, decision in changes
                        ],
                    },
                )
                session.add(item)
                return item.id

        item_id = await run_in_threadpool(prepare)
        return redirect("/review/portuguese/preview/" + item_id)

    def fingerprint(session, track):
        evidence = list(
            session.scalars(select(Evidence).where(Evidence.track_uri == track.uri))
        )
        return preview_fingerprint(track, evidence)

    def load_preview(session, preview_id):
        item = session.get(Preview, preview_id)
        has_fingerprints = item is not None and "fingerprints" in item.payload
        item = service._load_preview(
            session, preview_id, "language", check_revision=not has_fingerprints
        )
        if has_fingerprints:
            changes = language_changes(session, item.payload["uris"])
            if item.payload["taxonomy"] != revision(session)["taxonomy"] or any(
                fingerprint(session, track)
                != item.payload["fingerprints"].get(track.uri)
                for track, _ in changes
            ):
                raise ValueError(
                    "Os dados das faixas selecionadas mudaram. Prepare uma nova prévia."
                )
        return item

    @router.get("/review/portuguese/preview/{preview_id}")
    def show_preview(request: Request, preview_id: str):
        with db.session() as session:
            item = load_preview(session, preview_id)
        return render(request, "portuguese.html", preview=item)

    @router.post("/review/portuguese/confirm/{preview_id}")
    def confirm(preview_id: str):
        with service.reviewing(), db.session() as session:
            item = load_preview(session, preview_id)
            changes = language_changes(session, item.payload["uris"])
            db.backup()
            for track, decision in changes:
                track.manual_language = "pt-BR"
                track.language, track.status, track.genre_id = (
                    decision.language,
                    decision.status,
                    decision.genre_id,
                )
                track.reason, track.suggestions = decision.reason, decision.candidates
                track.classification_revision = revision(session)["taxonomy"]
                track.classified_at = utcnow()
            item.state = "done"
            bump(session)
        return redirect(
            "/review/portuguese",
            "Variante brasileira confirmada. Evidências reavaliadas sem novas consultas.",
        )

    return router
