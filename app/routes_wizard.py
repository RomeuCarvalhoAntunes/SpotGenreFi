"""Última etapa: rascunhos locais por gênero, sem escrever no Spotify."""

from collections import Counter

from fastapi import APIRouter, Request
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from app.analysis import selected_tracks
from app.db import bump, get_setting, revision, set_setting
from app.domain import catalogued, memberships
from app.models import Genre, Playlist, Track
from app.playlist_builder import validate_definition
from app.wizard import selection_key


def genre_counts(session):
    selection = get_setting(session, "analysis_wizard_selection")
    genres = {g.id: g for g in session.scalars(select(Genre))}
    counts = Counter()
    if selection is None:
        return selection, genres, counts
    version = revision(session)["taxonomy"]
    for track in session.scalars(selected_tracks(select(Track), selection)):
        if (
            track.playable
            and not track.local
            and track.uri.startswith("spotify:track:")
            and catalogued(track, genres, version)
        ):
            counts.update(memberships(track.genre_id, genres))
    return selection, genres, counts


def draft_rules(genre_id, selection):
    rule = {
        "mode": "all",
        "children": [{"field": "genre", "op": "is", "value": genre_id}],
    }
    if "uris" in selection:
        rule["catalog_scope"] = {
            "uris": sorted(
                {uri for uri in selection["uris"] if uri.startswith("spotify:track:")}
            )
        }
    else:
        sources = sorted(
            set(selection.get("playlists", []))
            | ({"liked"} if selection.get("liked") else set())
        )
        rule["catalog_scope"] = {"sources": sources}
    return rule


def wizard_routes(service, render, redirect):
    router, db = APIRouter(), service.db

    @router.get("/analysis/playlists")
    def playlists_step(request: Request):
        with db.session() as session:
            selection, genres, counts = genre_counts(session)
            registry = get_setting(session, "wizard_playlist_drafts", {})
            existing = []
            if selection is not None:
                prefix = selection_key(selection) + ":"
                ids = {
                    value
                    for key, value in registry.items()
                    if key.startswith(prefix) and type(value) is int
                }
                existing = (
                    list(
                        session.scalars(
                            select(Playlist)
                            .where(Playlist.id.in_(ids))
                            .order_by(Playlist.name)
                        )
                    )
                    if ids
                    else []
                )
        return render(
            request,
            "wizard_playlists.html",
            genre_choices=[
                {
                    "id": g.id,
                    "name": g.name,
                    "count": counts[g.id],
                    "subgenre": bool(g.parents),
                }
                for g in sorted(
                    genres.values(), key=lambda g: (bool(g.parents), g.name.casefold())
                )
                if not g.archived
            ],
            ready_count=sum(value > 0 for value in counts.values()),
            existing_drafts=existing,
            has_selection=selection is not None,
        )

    @router.post("/analysis/playlist-drafts")
    async def create_drafts(request: Request):
        form = await request.form()
        chosen = sorted(set(form.getlist("genre_ids")))
        if not chosen or len(chosen) > 100:
            raise ValueError("Escolha de um a 100 gêneros para preparar as playlists.")

        def prepare():
            with service.reviewing(), db.session() as session:
                selection, genres, counts = genre_counts(session)
                if selection is None:
                    raise ValueError(
                        "Escolha as músicas na Biblioteca antes de preparar playlists."
                    )
                if any(
                    key not in genres or genres[key].archived or not counts[key]
                    for key in chosen
                ):
                    raise ValueError(
                        "Escolha gêneros ativos com músicas classificadas nesta seleção."
                    )
                registry = dict(get_setting(session, "wizard_playlist_drafts", {}))
                created = reused = 0
                for key in chosen:
                    rules = draft_rules(key, selection)
                    validate_definition(rules, genres)
                    token = selection_key(selection) + ":" + key
                    playlist = (
                        session.get(Playlist, registry[token])
                        if type(registry.get(token)) is int
                        else None
                    )
                    if playlist is None:
                        # Reutiliza uma definição idêntica, sem alterar playlists editadas à mão.
                        playlist = next(
                            (
                                p
                                for p in session.scalars(
                                    select(Playlist).where(
                                        Playlist.name == genres[key].name
                                    )
                                )
                                if p.rules == rules
                            ),
                            None,
                        )
                    if playlist is None:
                        playlist = Playlist(name=genres[key].name, rules=rules)
                        session.add(playlist)
                        session.flush()
                        created += 1
                    else:
                        reused += 1
                    registry[token] = playlist.id
                if created:
                    bump(session)
                set_setting(session, "wizard_playlist_drafts", registry)
                return created, reused

        created, reused = await run_in_threadpool(prepare)
        return redirect(
            "/analysis/playlists",
            f"{created} rascunhos preparados · {reused} já existentes preservados. Nada foi enviado ao Spotify.",
        )

    return router
