"""Idiomas por dados locais, metadados de obra e análise opcional de letra."""

from fastapi import APIRouter, Request
from sqlalchemy import func, select
from starlette.concurrency import run_in_threadpool

from app.evidence import fresh
from app.language_detection import LANGUAGE_ANALYSIS_VERSION
from app.models import CatalogDecision, Evidence, Track
from app.track_data import album_images
from app.providers import LRCLIB_QUERY_VERSION
from app.language_metadata import METADATA_LANGUAGE_VERSION
from app.catalog_sources import valid_mbid
from app.language_pending import PENDING_REASONS, pending_language_reasons
from app.musixmatch import valid_isrc


def language_queue(session):
    tracks = list(session.scalars(select(Track).order_by(Track.title, Track.uri)))
    sources = {
        e.track_uri: e
        for e in session.scalars(select(Evidence).where(Evidence.provider == "lrclib"))
    }
    fixed = set(session.scalars(select(CatalogDecision.track_uri)))
    mb = {
        e.track_uri: e
        for e in session.scalars(
            select(Evidence).where(Evidence.provider == "musicbrainz")
        )
    }
    musixmatch = {
        e.track_uri: e
        for e in session.scalars(
            select(Evidence).where(Evidence.provider == "musixmatch")
        )
    }
    declared_language = []
    reprocess, missing, portuguese, search_missing, unresolved, metadata = (
        [],
        [],
        [],
        [],
        [],
        [],
    )
    for track in tracks:
        if track.language in {"mul", "und"}:
            unresolved.append(track)
            extra = musixmatch.get(track.uri)
            if (
                not track.manual_language
                and track.status != "confirmed"
                and valid_isrc(track.isrc)
                and track.duration_ms > 0
                and track.title
                and track.artist_names
                and not (extra and fresh(extra, track=track))
            ):
                declared_language.append(track)
            source = mb.get(track.uri)
            if (
                not track.manual_language
                and track.status != "confirmed"
                and source
                and fresh(source, track=track)
                and source.payload.get("matched")
                and valid_mbid(source.payload.get("recording_id"))
                and source.payload.get("language_metadata_version")
                != METADATA_LANGUAGE_VERSION
            ):
                metadata.append(track)
        frozen_uncertain = (
            track.status == "automatic"
            and track.language in {"und", "mul"}
            and track.uri in fixed
        )
        if (
            track.status == "confirmed"
            or track.manual_language
            or (
                (track.status == "automatic" or track.uri in fixed)
                and not frozen_uncertain
            )
        ):
            continue
        evidence = sources.get(track.uri)
        payload = evidence.payload if evidence else {}
        valid = bool(evidence and fresh(evidence, track=track))
        if track.language == "pt":
            portuguese.append(track)
        if track.language in {"und", "mul"} and (
            not valid or not payload.get("matched")
        ):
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
        "metadata": metadata,
        "declared_language": declared_language,
    }


def language_routes(service, render, redirect):
    router, db = APIRouter(), service.db

    @router.get("/languages")
    def overview(request: Request, page: int = 1):
        with db.session() as session:
            queue = language_queue(session)
            counts = {key: len(value) for key, value in queue.items()}
            total = session.scalar(select(func.count()).select_from(Track))
            page = max(1, min(page, max(1, (counts["unresolved"] + 49) // 50)))
            tracks = queue["unresolved"][(page - 1) * 50 : page * 50]
            covers = album_images(session, [track.uri for track in tracks])
            pending_reasons, reason_counts = pending_language_reasons(
                session, queue["unresolved"]
            )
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
            pending_reasons=pending_reasons,
            reason_counts=reason_counts,
            reason_labels=PENDING_REASONS,
            musixmatch_configured=bool(service.enricher.settings.musixmatch_key),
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
                language_task="reprocess",
            )
            return len(uris)

        count = await run_in_threadpool(start)
        return redirect(
            "/analysis",
            f"Reidentificando o idioma de {count} faixas no LRCLIB. As outras fontes não serão consultadas.",
        )

    @router.post("/languages/resolve")
    async def resolve_cached(request: Request):
        await request.form()
        summary = await run_in_threadpool(service.resolve_language_data)
        return redirect(
            "/languages",
            f"{summary['languages_changed']} idiomas atualizados com os dados salvos; {summary['reused_recordings']} gravações reaproveitadas. Sem consultas externas, áudio ou novas letras.",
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
                language_task="search_missing",
            )
            return len(uris)

        count = await run_in_threadpool(start)
        return redirect(
            "/analysis",
            f"Buscando letras de {count} faixas por uma consulta alternativa no LRCLIB. As buscas anteriores e as outras fontes não serão repetidas.",
        )

    @router.post("/languages/query-metadata")
    async def query_metadata(request: Request):
        form = await request.form()
        limit = form.get("limit", "50")
        if limit not in {"50", "all"}:
            raise ValueError("Selecione até 50 ou todos os metadados pendentes.")

        def start():
            service.require_idle()
            with db.session() as session:
                items = language_queue(session)["metadata"]
                uris = [track.uri for track in (items[:50] if limit == "50" else items)]
            if not uris:
                raise ValueError(
                    "Não há metadados de idioma pendentes em gravações já identificadas."
                )
            service.start(
                "classify",
                force=True,
                selection={"uris": uris},
                providers=["musicbrainz"],
                language_task="metadata",
            )
            return len(uris)

        total = await run_in_threadpool(start)
        return redirect(
            "/analysis",
            f"Consultando metadados de idioma de {total} gravações MusicBrainz já identificadas. Sem áudio ou texto de letras.",
        )

    @router.post("/languages/query-declared")
    async def query_declared(request: Request):
        form = await request.form()
        limit = form.get("limit", "50")
        if limit not in {"50", "all"}:
            raise ValueError("Selecione até 50 ou todas as faixas pendentes.")

        def start():
            service.require_idle()
            if not service.enricher.settings.musixmatch_key:
                raise ValueError(
                    "Preencha MUSIXMATCH_API_KEY no .env e reinicie a aplicação. Nenhuma consulta foi executada."
                )
            with db.session() as session:
                tracks = language_queue(session)["declared_language"]
                uris = [t.uri for t in (tracks[:50] if limit == "50" else tracks)]
            if not uris:
                raise ValueError(
                    "Não há consultas pendentes com ISRC, créditos e duração suficientes."
                )
            service.start(
                "classify",
                selection={"uris": uris},
                providers=["musixmatch"],
                language_task="declared_language",
            )
            return len(uris)

        total = await run_in_threadpool(start)
        return redirect(
            "/analysis",
            f"Consultando idioma declarado de {total} gravações no Musixmatch; gêneros preservados.",
        )

    return router
