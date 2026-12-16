"""Confirmação explícita da variante brasileira com prévia versionada."""

from types import SimpleNamespace
import uuid

from fastapi import APIRouter, Request
from sqlalchemy import func, select

from app.classifier import classify
from app.db import bump, revision
from app.models import Evidence, Genre, Preview, Track, utcnow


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
        )
        evidence = list(
            session.scalars(select(Evidence).where(Evidence.track_uri == track.uri))
        )
        decision = classify(candidate, evidence, genres)
        changes.append((track, decision))
    return changes


def review_routes(service, render, redirect, local_edit):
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
    @local_edit
    async def preview(request: Request):
        form = await request.form()
        with db.session() as session:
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
        return redirect("/review/portuguese/preview/" + item.id)

    @router.get("/review/portuguese/preview/{preview_id}")
    def show_preview(request: Request, preview_id: str):
        with db.session() as session:
            item = service._load_preview(session, preview_id, "language")
        return render(request, "portuguese.html", preview=item)

    @router.post("/review/portuguese/confirm/{preview_id}")
    @local_edit
    def confirm(preview_id: str):
        with db.session() as session:
            item = service._load_preview(session, preview_id, "language")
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
