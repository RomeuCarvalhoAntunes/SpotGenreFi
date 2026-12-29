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
from app.language_decisions import pending_work, language_summary, STATE_LABELS
from app.db import get_setting
from app.models import LanguageDecision
from app.wikidata_direct import direct_pending
from app.language_llm import llm_pending
from app.language_web import web_pending


def language_queue(session, settings=None):
    from app.analysis import selected_tracks

    selection = get_setting(session, "analysis_wizard_selection")
    tracks = list(
        session.scalars(
            selected_tracks(select(Track), selection).order_by(Track.title, Track.uri)
        )
    )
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
    reprocess, missing, portuguese, search_missing, unresolved, metadata = (
        [],
        [],
        [],
        [],
        [],
        [],
    )
    manual_local = []
    for track in tracks:
        if track.local or track.uri.startswith("spotify:local:"):
            if track.language in {"und", "mul"}:
                manual_local.append(track)
            continue
        if track.language in {"mul", "und"}:
            unresolved.append(track)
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
    queues = {
        "direct": direct_pending(session),
        "llm": llm_pending(session),
        "web": web_pending(session),
        "manual_local": manual_local,
        "complete": pending_work(
            session, genius_enabled=bool(settings and settings.genius_access_token)
        ),
        "reprocess": reprocess,
        "missing": missing,
        "portuguese": portuguese,
        "search_missing": search_missing,
        "unresolved": unresolved,
        "metadata": metadata,
    }

    allowed = {t.uri for t in tracks}
    return {
        key: [t for t in items if t.uri in allowed] for key, items in queues.items()
    }


def get_setting_snapshot(db):
    with db.session() as session:
        return get_setting(session, "language_source_benchmark", {})


def language_routes(service, render, redirect):
    router, db = APIRouter(), service.db

    @router.get("/languages")
    def overview(request: Request, page: int = 1):
        with db.session() as session:
            queue = language_queue(session, service.enricher.settings)
            counts = {key: len(value) for key, value in queue.items()}
            from app.analysis import selected_tracks

            selection = get_setting(session, "analysis_wizard_selection")
            total = len(
                list(session.scalars(selected_tracks(select(Track.uri), selection)))
            )
            page = max(1, min(page, max(1, (counts["unresolved"] + 49) // 50)))
            tracks = queue["unresolved"][(page - 1) * 50 : page * 50]
            covers = album_images(session, [track.uri for track in tracks])
            pending_reasons, reason_counts = pending_language_reasons(
                session, queue["unresolved"]
            )
            summary = language_summary(
                session, include_local=False, selection=selection
            )
            report = get_setting(session, "language_workflow_report", {})
            decisions = {
                x.track_uri: x for x in session.scalars(select(LanguageDecision))
            }
            from app.title_language import title_candidates

            _, title_preview = title_candidates(session, selection=selection)
            from app.language_source_audit import source_coverage

            coverage = source_coverage(session)
            from app.language_pipeline import STAGES
        from app.language_flow import language_flow, STAGE_DEFINITIONS

        stats = service.dashboard()
        return render(
            request,
            "languages.html",
            stats=stats,
            language_flow=language_flow(
                stats.get("execution", {}),
                busy=stats.get("busy", False),
                job=stats.get("job"),
            ),
            stage_definitions=STAGE_DEFINITIONS,
            counts=counts,
            tracks=tracks,
            covers=covers,
            page=page,
            analysis_version=LANGUAGE_ANALYSIS_VERSION,
            library_total=summary["total"],
            identified=summary["identified"],
            local_total=total - summary["total"],
            pending_reasons=pending_reasons,
            reason_counts=reason_counts,
            reason_labels=PENDING_REASONS,
            summary=summary,
            workflow_report=report,
            decisions=decisions,
            state_labels=STATE_LABELS,
            title_preview=title_preview,
            genius_configured=bool(service.enricher.settings.genius_access_token),
            source_coverage=coverage,
            source_benchmark=get_setting_snapshot(db),
            search_stages=STAGES,
        )

    @router.post("/languages/lookup-web")
    async def lookup_web(request: Request):
        await request.form()

        def start():
            service.require_idle()
            with db.session() as session:
                uris = [track.uri for track in language_queue(session)["web"]]
            if uris:
                service.start("classify", selection={"uris": uris}, language_task="web")
            return len(uris)

        count = await run_in_threadpool(start)
        return redirect(
            "/analysis" if count else "/languages",
            (
                f"Conferindo {count} letras originais diretamente no Vagalume por scraping, sem usar a cota do ChatGPT."
                if count
                else "As buscas diretas já foram concluídas. Resultados salvos foram preservados."
            ),
        )

    @router.post("/languages/lookup-identifiers")
    async def lookup_identifiers(request: Request):
        await request.form()

        def start():
            service.require_idle()
            with db.session() as session:
                uris = [track.uri for track in language_queue(session)["direct"]]
            if not uris:
                return 0
            service.start("classify", selection={"uris": uris}, language_task="direct")
            return len(uris)

        count = await run_in_threadpool(start)
        return redirect(
            "/analysis" if count else "/languages",
            (
                f"Buscando idiomas de {count} faixas por Spotify ID e ISRC, sem consultar MusicBrainz ou letras."
                if count
                else "As buscas pelos identificadores atuais já foram concluídas. Resultados sem idioma suficiente permanecem pendentes."
            ),
        )

    @router.post("/languages/run")
    async def run_languages(request: Request):
        form = await request.form()
        title_fallback = form.get("title_fallback") == "1"
        title_limit = (
            int(form["title_fallback_limit"])
            if title_fallback and form.get("title_fallback_limit")
            else None
        )

        def start():
            service.require_idle()
            with db.session() as session:
                from app.language_decisions import unresolved_query

                from app.analysis import selected_tracks

                selection = get_setting(session, "analysis_wizard_selection")
                tracks = list(
                    session.scalars(selected_tracks(unresolved_query(), selection))
                )
                uris = [track.uri for track in tracks]
            if not uris:
                return 0
            service.start(
                "classify",
                selection={"uris": uris},
                language_task="search",
                title_fallback=title_fallback,
                title_fallback_limit=title_limit,
            )
            return len(uris)

        count = await run_in_threadpool(start)
        return redirect(
            "/languages#language-search-flow",
            (
                f"Fluxo completo de idiomas iniciado para {count} músicas; fontes concluídas serão reutilizadas e o título fica por último."
                if count
                else "Todas as consultas elegíveis já foram concluídas. As pendências sem evidência continuam identificadas na lista."
            ),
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

    return router
