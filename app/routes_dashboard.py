"""Detalhes dos indicadores: somente leitura do catálogo, sem consultas externas."""

from collections import Counter
import math
import re
from urllib.parse import quote, urlencode

from fastapi import APIRouter, Request
from sqlalchemy import select

from app.dashboard_data import (
    direct_lastfm_ids,
    generated_genre_playlists,
    service_coverage,
    DASHBOARD_SERVICES,
    has_date,
    is_spotify_track,
    origins_by_track,
    personal_language_ids,
)
from app.db import get_setting, revision
from app.domain import catalogued, memberships
from app.library_stats import duplicate_groups
from app.models import Evidence, Genre, LanguageDecision, Origin, Track, Playlist
from app.track_data import album_images

TITLES = {
    "generated-playlists": "Playlists de gêneros geradas pelo GenreFi",
    "not-classified": "Músicas não catalogadas",
    "undated": "Músicas sem datas",
    "without-tags": "Músicas sem tags nos serviços",
    "enriched": "Músicas com alguma tag disponível",
    "tags-track": "Músicas com tags da própria faixa",
    "tags-album": "Músicas com tags do álbum",
    "tags-artist": "Músicas com tags do artista",
    "service": "Dados por serviço",
    "catalog": "Músicas únicas do catálogo",
    "liked": "Músicas curtidas importadas",
    "playlists": "Playlists da conta",
    "imported-playlists": "Playlists importadas",
    "shared": "Músicas em mais de uma playlist",
    "duplicates": "Possíveis duplicatas",
    "local": "Arquivos locais",
    "languages": "Músicas com idioma definido",
    "language-pending": "Idiomas ainda não definidos",
    "classified": "Músicas catalogadas",
    "personal-languages": "Idiomas atribuídos por regra pessoal",
    "instrumental": "Instrumentais",
    "lastfm-direct": "Faixas com tags diretas do Last.fm",
    "dated": "Faixas com data disponível",
    "genre": "Músicas do gênero",
}


def dashboard_routes(service, render):
    router, db = APIRouter(), service.db

    def load(session):
        tracks = list(session.scalars(select(Track)))
        origins = list(session.scalars(select(Origin)))
        return tracks, origins, origins_by_track(origins)

    def sources(session, origins):
        available = get_setting(session, "available_playlists", {"items": []}).get(
            "items", []
        )
        names = {o.source_id: o.source_name for o in origins}
        items = {i["id"]: {**i, "known_remote": True} for i in available}
        counts = Counter(o.source_id for o in origins)
        imported = set(counts) | set(get_setting(session, "origin_stats", {}))
        for identity in imported:
            items.setdefault(
                identity,
                {
                    "id": identity,
                    "name": names.get(identity) or "Nome não disponível",
                    "image": "",
                },
            )
        items["liked"] = {
            "id": "liked",
            "name": "Músicas curtidas",
            "image": "/static/brand/liked-songs.svg",
        }
        for identity, item in items.items():
            item["count"] = counts[identity]
            item["imported"] = identity in imported
        return items

    @router.get("/dashboard/details/{kind}")
    def details(
        request: Request, kind: str, page: int = 1, genre: str = "", provider: str = ""
    ):
        if kind not in TITLES:
            raise ValueError("Indicador não encontrado.")
        with db.session() as session:
            tracks, origins, origin_map = load(session)
            genres = {g.id: g for g in session.scalars(select(Genre))}
            taxonomy = revision(session)["taxonomy"]
            rows, groups, playlists = [], [], []
            title, note = (
                TITLES[kind],
                "Dados do catálogo importado. Nenhuma análise é iniciada ao abrir estes dados.",
            )
            if kind == "generated-playlists":
                playlists = sorted(
                    generated_genre_playlists(list(session.scalars(select(Playlist)))),
                    key=lambda p: (p.name.casefold(), p.id),
                )
                note = "Playlists com regra de inclusão de gênero ou subgênero e pelo menos uma publicação concluída no Spotify. Rascunhos e publicações não concluídas ficam fora. Esta lista usa o histórico local; não consulta o Spotify ao abrir."
            elif kind in {"playlists", "imported-playlists"}:
                playlists = [
                    i
                    for i in sources(session, origins).values()
                    if i["id"] != "liked"
                    and (
                        i["imported"]
                        if kind == "imported-playlists"
                        else i.get("known_remote")
                    )
                ]
                playlists.sort(
                    key=lambda i: (
                        -(
                            i["count"]
                            if kind == "imported-playlists"
                            else (
                                i.get("total")
                                if isinstance(i.get("total"), int)
                                else i["count"]
                            )
                        ),
                        i["name"].casefold(),
                    )
                )
                note = "Nomes e capas da última atualização do Spotify. O contador de músicas mostra somente as importadas."
            elif kind == "duplicates":
                groups = duplicate_groups(tracks)
                extras = sum(len(g) - 1 for g in groups)
                note = f"{extras} possíveis repetições em {len(groups)} grupos. Cada grupo inclui uma referência para comparação; nenhum arquivo é unido ou removido."
            else:
                if kind in {
                    "enriched",
                    "without-tags",
                    "service",
                    "tags-track",
                    "tags-album",
                    "tags-artist",
                }:
                    coverage, enriched, tag_coverage = service_coverage(session, tracks)
                    if kind == "service":
                        if provider not in DASHBOARD_SERVICES:
                            raise ValueError("Serviço não encontrado.")
                        title = "Músicas com dados · " + DASHBOARD_SERVICES[provider][0]
                        uris = coverage[provider]
                        note = "Correspondências salvas, sem erro e vinculadas à identidade atual da faixa. Inclui dados de contexto; não equivale à confirmação de idioma ou gênero."
                    elif kind == "without-tags":
                        uris = {t.uri for t in tracks if is_spotify_track(t)} - enriched
                        note = "Sem tags válidas de faixa, álbum ou artista nas evidências salvas. Isso não significa ausência de idioma, datas ou outros metadados."
                    elif kind.startswith("tags-"):
                        uris = tag_coverage[kind.removeprefix("tags-")]
                        note = "Conta músicas distintas com tags disponíveis neste nível. A mesma música pode aparecer em mais de um indicador. Tags do álbum e do artista são contexto e não definem o gênero da faixa. Nenhum desses indicadores significa enriquecimento completo."
                    else:
                        uris = enriched
                        note = "Músicas com tags de faixa, álbum ou artista obtidas em serviços externos. Tags de álbum e artista são contexto; não classificam a faixa automaticamente."
                    rows = [t for t in tracks if t.uri in uris]
                elif kind == "catalog":
                    rows = tracks
                elif kind == "liked":
                    uris = {o.track_uri for o in origins if o.source_id == "liked"}
                    rows = [t for t in tracks if t.uri in uris]
                    remote = get_setting(session, "liked_total", {}).get("total")
                    note = (
                        f"{len(rows)} curtidas importadas disponíveis para consulta"
                        + (
                            f", de {remote} curtidas na última atualização do Spotify."
                            if remote is not None
                            else "."
                        )
                    )
                elif kind == "shared":
                    rows = [t for t in tracks if len(origin_map.get(t.uri, [])) > 1]
                elif kind == "local":
                    rows = [t for t in tracks if not is_spotify_track(t)]
                    note = "Os nomes abaixo são os registrados no Spotify. O nome físico e o caminho dos arquivos no computador não são informados pelo Spotify."
                elif kind == "languages":
                    rows = [
                        t
                        for t in tracks
                        if is_spotify_track(t) and t.language not in {"und", "mul"}
                    ]
                elif kind == "language-pending":
                    rows = [
                        t
                        for t in tracks
                        if is_spotify_track(t) and t.language in {"und", "mul"}
                    ]
                elif kind == "not-classified":
                    rows = [
                        t
                        for t in tracks
                        if is_spotify_track(t) and not catalogued(t, genres, taxonomy)
                    ]
                elif kind == "undated":
                    rows = [
                        t for t in tracks if is_spotify_track(t) and not has_date(t)
                    ]
                elif kind == "classified":
                    rows = [
                        t
                        for t in tracks
                        if is_spotify_track(t) and catalogued(t, genres, taxonomy)
                    ]
                elif kind == "personal-languages":
                    uris = personal_language_ids(session, tracks)
                    rows = [t for t in tracks if t.uri in uris]
                elif kind == "instrumental":
                    rows = [
                        t for t in tracks if is_spotify_track(t) and t.language == "zxx"
                    ]
                elif kind == "lastfm-direct":
                    uris = direct_lastfm_ids(session, tracks)
                    rows = [t for t in tracks if t.uri in uris]
                elif kind == "dated":
                    rows = [t for t in tracks if is_spotify_track(t) and has_date(t)]
                elif kind == "genre":
                    profile = genres.get(genre)
                    if profile is None or profile.archived:
                        raise ValueError("Gênero não encontrado.")
                    title = profile.name
                    rows = [
                        t
                        for t in tracks
                        if catalogued(t, genres, taxonomy)
                        and genre in memberships(t.genre_id, genres)
                    ]
                    note = "Músicas catalogadas neste gênero, incluindo subgêneros cujo pai dominante é este gênero."
            rows.sort(key=lambda t: (t.title.casefold(), t.uri))
            items = (
                playlists
                if kind in {"playlists", "imported-playlists", "generated-playlists"}
                else groups if kind == "duplicates" else rows
            )
            size = 10 if kind == "duplicates" else 50
            total, pages = len(items), max(1, math.ceil(len(items) / size))
            page = max(1, min(page, pages))
            start = (page - 1) * size
            visible = items[start : start + size]
            shown_tracks = (
                [t for g in visible for t in g]
                if kind == "duplicates"
                else (
                    []
                    if playlists
                    or kind
                    in {"playlists", "imported-playlists", "generated-playlists"}
                    else visible
                )
            )
            covers = album_images(session, [t.uri for t in shown_tracks])
        base = "/dashboard/details/" + kind

        def link(target):
            return (
                base
                + "?"
                + urlencode(
                    {
                        "page": target,
                        **({"genre": genre} if genre else {}),
                        **({"provider": provider} if provider else {}),
                    }
                )
            )

        return render(
            request,
            "_dashboard_details.html",
            kind=kind,
            title=title,
            note=note,
            items=visible,
            total=total,
            page=page,
            pages=pages,
            prev_url=link(page - 1),
            next_url=link(page + 1),
            covers=covers,
            origin_map=origin_map,
        )

    @router.get("/dashboard/source/{identity}")
    def source(request: Request, identity: str, page: int = 1):
        with db.session() as session:
            tracks, origins, origin_map = load(session)
            item = sources(session, origins).get(identity)
            if item is None:
                raise ValueError("Playlist não encontrada nos dados disponíveis.")
            uris = {o.track_uri for o in origins if o.source_id == identity}
            rows = sorted(
                (t for t in tracks if t.uri in uris),
                key=lambda t: (t.title.casefold(), t.uri),
            )
            total = len(rows)
            pages = max(1, math.ceil(total / 50))
            page = max(1, min(page, pages))
            items = rows[(page - 1) * 50 : page * 50]
            covers = album_images(session, [t.uri for t in items])
        base = "/dashboard/source/" + quote(identity, safe="")
        return render(
            request,
            "_dashboard_details.html",
            kind="source",
            title=item["name"],
            note="Somente músicas importadas desta playlist. A consulta não sincroniza nem altera dados.",
            items=items,
            total=total,
            page=page,
            pages=pages,
            prev_url=base + f"?page={page-1}",
            next_url=base + f"?page={page+1}",
            covers=covers,
            origin_map=origin_map,
        )

    @router.get("/dashboard/track")
    def track_details(request: Request, uri: str):
        with db.session() as session:
            track = session.get(Track, uri)
            if track is None:
                raise ValueError("Música não encontrada no catálogo importado.")
            cover = album_images(session, [uri]).get(uri, "")
            decision = session.get(LanguageDecision, uri)
            direct_tags = []
            if uri in direct_lastfm_ids(session, [track]):
                source = session.scalar(
                    select(Evidence).where(
                        Evidence.track_uri == uri, Evidence.provider == "lastfm"
                    )
                )
                direct_tags = source.payload.get("tags", []) if source else []
            origins = origins_by_track(
                list(session.scalars(select(Origin).where(Origin.track_uri == uri)))
            ).get(uri, [])
        spotify_id = (
            uri.removeprefix("spotify:track:")
            if uri.startswith("spotify:track:")
            else ""
        )
        return render(
            request,
            "_dashboard_track.html",
            track=track,
            cover=cover,
            origins=origins,
            decision=decision,
            direct_tags=direct_tags,
            spotify_id=(
                spotify_id if re.fullmatch(r"[A-Za-z0-9]{22}", spotify_id) else ""
            ),
        )

    return router
