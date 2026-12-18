"""Fila de idioma: atualiza apenas análises antigas e incertas da letra."""

from fastapi import APIRouter, Request
from sqlalchemy import func, select
from starlette.concurrency import run_in_threadpool

from app.evidence import fresh
from app.language_detection import LANGUAGE_ANALYSIS_VERSION
from app.models import CatalogDecision, Evidence, Track
from app.track_data import album_images
from app.providers import LRCLIB_QUERY_VERSION


def language_queue(session):
    tracks = list(session.scalars(select(Track).order_by(Track.title, Track.uri)))
    sources = {
        e.track_uri: e
        for e in session.scalars(select(Evidence).where(Evidence.provider == "lrclib"))
    }
    fixed = set(session.scalars(select(CatalogDecision.track_uri)))
    reprocess, missing, portuguese, search_missing, unresolved = [], [], [], [], []
    for track in tracks:
        if track.language in {"mul", "und"}:
            unresolved.append(track)
        if (
            track.status in {"confirmed", "automatic"}
            or track.manual_language
            or track.uri in fixed
        ):
            continue
        evidence = sources.get(track.uri)
        payload = evidence.payload if evidence else {}
        valid = bool(evidence and fresh(evidence, track=track))
        if track.language == "pt":
            portuguese.append(track)
        if not valid or not payload.get("matched"):
            missing.append(track)
            if (
                valid
                and not payload.get("matched")
                and payload.get("query_version") != LRCLIB_QUERY_VERSION
                and track.title
                and track.artist_names
            ):
                search_missing.append(track)
        if (
            valid
            and payload.get("matched")
            and payload.get("language") not in {None, "en", "pt", "pt-BR", "es", "zxx"}
            and payload.get("language_analysis_version") != LANGUAGE_ANALYSIS_VERSION
            and type(payload.get("record_id")) is int
            and payload["record_id"] > 0
        ):
            reprocess.append(track)
    return {
        "reprocess": reprocess,
        "missing": missing,
        "portuguese": portuguese,
        "search_missing": search_missing,
        "unresolved": unresolved,
    }


def language_routes(service, render, redirect):
    router, db = APIRouter(), service.db

    @router.get("/languages")
    def overview(request: Request, page: int = 1):
        with db.session() as session:
            queue = language_queue(session)
            counts = {key: len(value) for key, value in queue.items()}
            total = session.scalar(select(func.count()).select_from(Track))
            page = max(1, min(page, max(1, (counts["reprocess"] + 49) // 50)))
            tracks = queue["reprocess"][(page - 1) * 50 : page * 50]
            covers = album_images(session, [track.uri for track in tracks])
        return render(
            request,
            "languages.html",
            counts=counts,
            tracks=tracks,
            covers=covers,
            page=page,
            analysis_version=LANGUAGE_ANALYSIS_VERSION,
            library_total=total,
            identified=total - counts["unresolved"],
        )

    @router.post("/languages/reprocess")
    async def reprocess(request: Request):
        form = await request.form()
        limit = form.get("limit", "50")
        if limit not in {"50", "all"}:
            raise ValueError(
                "Selecione um lote de 50 ou todas as análises antigas pendentes."
            )

        def start():
            service.require_idle()
            with db.session() as session:
                tracks = language_queue(session)["reprocess"]
                uris = [
                    track.uri for track in (tracks[:50] if limit == "50" else tracks)
                ]
            if not uris:
                raise ValueError(
                    "Não há análises antigas e incertas da letra para reprocessar."
                )
            service.start(
                "classify",
                force=True,
                selection={"uris": uris},
                providers=["lrclib"],
                language_reprocess=True,
            )
            return len(uris)

        count = await run_in_threadpool(start)
        return redirect(
            "/analysis",
            f"Reidentificando o idioma de {count} faixas no LRCLIB. As outras fontes não serão consultadas.",
        )

    @router.post("/languages/search-missing")
    async def search_missing(request: Request):
        form = await request.form()
        limit = form.get("limit", "50")
        if limit not in {"50", "all"}:
            raise ValueError(
                "Selecione um lote de 50 ou todas as buscas alternativas pendentes."
            )

        def start():
            service.require_idle()
            with db.session() as session:
                tracks = language_queue(session)["search_missing"]
                uris = [
                    track.uri for track in (tracks[:50] if limit == "50" else tracks)
                ]
            if not uris:
                raise ValueError(
                    "Não há buscas alternativas pendentes; resultados concluídos foram preservados."
                )
            service.start(
                "classify",
                force=True,
                selection={"uris": uris},
                providers=["lrclib"],
                language_search_missing=True,
            )
            return len(uris)

        count = await run_in_threadpool(start)
        return redirect(
            "/analysis",
            f"Buscando letras de {count} faixas por uma consulta alternativa no LRCLIB. As buscas anteriores e as outras fontes não serão repetidas.",
        )

    return router
