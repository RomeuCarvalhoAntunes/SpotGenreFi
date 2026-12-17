"""Rascunhos e simulações locais; publicação continua no fluxo de confirmação."""

import json
import uuid

from fastapi import APIRouter, Request
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from app.db import bump, revision
from app.models import Genre, Origin, Playlist, Preview, Track
from app.playlist_builder import (
    EXCLUSION_LABELS,
    SORT_FIELDS,
    assemble,
    source_context,
    source_options,
    validate_definition,
)
from app.track_data import album_images


def playlist_routes(app, service, render, redirect):
    router = APIRouter()
    db = service.db

    def editor(request, playlist=None):
        with db.session() as session:
            origins = list(session.scalars(select(Origin)))
        return render(
            request,
            "playlist.html",
            playlist=playlist,
            initial_rules=playlist.rules
            if playlist
            else {"mode": "all", "children": []},
            source_options=source_options(origins),
            sort_fields=SORT_FIELDS,
        )

    @router.get("/playlists/new")
    def new_playlist(request: Request):
        return editor(request)

    @router.get("/playlists/local-preview/{preview_id}")
    def local_preview(request: Request, preview_id: str, offset: int = 0):
        offset = max(0, offset)
        with db.session() as session:
            preview = service._load_preview(
                session, preview_id, "assembly", check_revision=False
            )
            genres = {item.id: item for item in session.scalars(select(Genre))}
            sources = source_context(session.scalars(select(Origin)))
            tracks = list(session.scalars(select(Track)))
            version = revision(session)["taxonomy"]
        result = assemble(tracks, preview.payload["rules"], genres, version, sources)
        offset = min(offset, max(0, (len(result.tracks) - 1) // 100 * 100))
        rows = result.tracks[offset : offset + 100]
        with db.session() as session:
            images = album_images(session, [track.uri for track in rows])
        return render(
            request,
            "assembly.html",
            preview=preview,
            result=result,
            rows=rows,
            offset=offset,
            images=images,
            exclusion_labels=EXCLUSION_LABELS,
        )

    def definition(form):
        try:
            rules = json.loads(form.get("rules", "{}"))
        except ValueError:
            raise ValueError("As condições da playlist são inválidas.") from None
        name = form.get("name", "").strip()
        if len(name) > 100:
            raise ValueError("Informe um nome de até 100 caracteres.")
        return name, rules

    @router.post("/playlists/preview-local")
    async def prepare_local(request: Request):
        form = await request.form()
        name, rules = definition(form)

        def prepare():
            with service.reviewing(), db.session() as session:
                genres = {item.id: item for item in session.scalars(select(Genre))}
                validate_definition(rules, genres)
                preview = Preview(
                    id=uuid.uuid4().hex,
                    kind="assembly",
                    revision=revision(session)["number"],
                    payload={"name": name or "Seleção sem nome", "rules": rules},
                )
                session.add(preview)
                return preview.id

        preview_id = await run_in_threadpool(prepare)
        return redirect("/playlists/local-preview/" + preview_id)

    @router.post("/playlists/save")
    async def save_playlist(request: Request):
        form = await request.form()
        name, rules = definition(form)
        if not name:
            raise ValueError("Informe um nome de até 100 caracteres.")

        def save():
            with service.reviewing(), db.session() as session:
                genres = {item.id: item for item in session.scalars(select(Genre))}
                validate_definition(rules, genres)
                playlist = (
                    session.get(Playlist, int(form["id"]))
                    if form.get("id")
                    else Playlist(name=name, rules=rules)
                )
                if playlist is None:
                    raise ValueError("Playlist não encontrada.")
                enabled = form.get("enabled") == "1"
                changed = playlist.id is None or (
                    playlist.name,
                    playlist.rules,
                    playlist.enabled,
                ) != (name, rules, enabled)
                playlist.name, playlist.rules, playlist.enabled = name, rules, enabled
                if changed:
                    playlist.state = "pending"
                    bump(session)
                session.add(playlist)

        await run_in_threadpool(save)
        return redirect(
            "/playlists",
            "Regras salvas localmente. Confira as mudanças antes de sincronizar com o Spotify.",
        )

    @router.get("/playlists/{playlist_id}")
    def edit_playlist(request: Request, playlist_id: int):
        with db.session() as session:
            playlist = session.get(Playlist, playlist_id)
            if playlist is None:
                raise ValueError("Playlist não encontrada.")
        return editor(request, playlist)

    app.include_router(router)
