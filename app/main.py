from contextlib import asynccontextmanager
from functools import wraps
import hashlib
import hmac
import json
import inspect
import logging
from pathlib import Path
import secrets
import re
import time
from urllib.parse import quote, urlencode, urlparse

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    RedirectResponse,
    Response,
)
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.catalog import CLASSIFICATION_LABELS, catalog_csv, catalog_query
from app.calibration import Calibration
from app.routes_calibration import calibration_routes
from app.routes_review import review_routes
from app.routes_playlists import playlist_routes
from app.routes_tag_mapping import tag_mapping_routes
from app.routes_enrichment import enrichment_routes
from app.routes_dashboard import dashboard_routes
from app.routes_languages import language_routes, language_queue
from app.language_tasks import TASK_PROVIDERS, language_task as execution_language_task
from app.cataloguing import review_category, review_token
from app.review_reasons import REVIEW_REASONS
from starlette.concurrency import run_in_threadpool
from app.config import Settings, app_env
from app.db import Database, bump, get_setting, revision, set_setting
from app.domain import LANGUAGES, validate_profile
from app.evidence import OUTCOMES, fresh
from app.source_selection import choose_sources
from app.playlist_metadata import normalize_playlist, has_owner_metadata
from app.track_data import album_images, metadata
from app.enrichment import Enricher
from app.models import (
    Evidence,
    CatalogDecision,
    SourceAttempt,
    Genre,
    Job,
    Origin,
    Playlist,
    Preview,
    Proposal,
    Setting,
    Track,
)
from app.service import Service
from app.setup import setup_checks, valid_callback
from app.spotify import Spotify, spotify_image, same_account
from app.taxonomy import normalize
from app.navigation import navigation
from app.analysis_flow import analysis_flow
from app.dashboard_view import dashboard_view
from app.account_data import profile_data

ROOT = Path(__file__).parent
STATUS = {
    **CLASSIFICATION_LABELS,
    "running": "Em andamento",
    "done": "Concluído",
    "interrupted": "Interrompido",
    "stopped": "Parado",
    "synced": "Sincronizada",
    "syncing": "Sincronizando",
}


def create_app(settings=None):
    settings = settings or Settings.from_env()
    callback_path = (
        urlparse(settings.redirect_uri).path
        if valid_callback(settings.redirect_uri)
        else "/auth/callback"
    )
    database = Database(settings.data_dir)
    spotify = Spotify(settings)
    service = Service(database, spotify, Enricher(settings))
    if not spotify.connected:
        with service.editing():
            service.clear_account()
    calibration = Calibration(service)

    def local_edit(function):
        # A mesma trava protege edições locais, prévias e operações em segundo plano.
        if inspect.iscoroutinefunction(function):

            @wraps(function)
            async def asynchronous(*args, **kwargs):
                with service.editing():
                    return await function(*args, **kwargs)

            return asynchronous

        @wraps(function)
        def synchronous(*args, **kwargs):
            with service.editing():
                return function(*args, **kwargs)

        return synchronous

    secret_path = settings.data_dir / "session.key"
    if not secret_path.exists():
        secret_path.write_bytes(secrets.token_bytes(32))
        secret_path.chmod(0o600)
    secret = secret_path.read_bytes()

    async def csrf_guard(request: Request):
        if request.method not in {"POST", "PUT", "DELETE", "PATCH"}:
            return
        origin = request.headers.get("origin")
        if origin and urlparse(origin).netloc != request.headers.get("host"):
            raise ValueError("Origem da operação inválida.")
        token = request.headers.get("x-csrf-token")
        if not token:
            form = await request.form()
            token = form.get("csrf", "")
        if not isinstance(token, str) or not hmac.compare_digest(
            token, request.state.csrf
        ):
            from fastapi import HTTPException

            raise HTTPException(403, "Atualize a página antes de enviar o formulário.")

    @asynccontextmanager
    async def lifespan(app):
        yield
        service.codex_account.close()
        if not service.work_lock.locked():
            database.engine.dispose()

    app = FastAPI(
        title="GenreFi",
        dependencies=[Depends(csrf_guard)],
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
    )
    app.state.db, app.state.service, app.state.settings = database, service, settings
    app.add_middleware(
        TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"]
    )
    app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")
    templates = Jinja2Templates(directory=ROOT / "templates")
    from app.providers import (
        provider_labels,
        PROVIDERS,
        DEFAULT_ANALYSIS_PROVIDERS,
        resolve_providers,
    )

    templates.env.globals["provider_names"] = provider_labels(settings)
    templates.env.filters["urlquote"] = lambda value: quote(str(value), safe="")
    templates.env.filters["pretty"] = lambda value: json.dumps(
        value, ensure_ascii=False, indent=2
    )

    @app.middleware("http")
    async def session_middleware(request, call_next):
        if (
            not request.url.path.startswith("/static/")
            and request.url.path != "/health"
        ):
            service.cleanup_disconnected()
        cookie = request.cookies.get("sg_session", "")
        if len(cookie) != 64:
            cookie = secrets.token_hex(32)
        request.state.session_id = cookie
        request.state.csp_nonce = secrets.token_urlsafe(24)
        request.state.csrf = hmac.new(
            secret, cookie.encode(), hashlib.sha256
        ).hexdigest()
        response = await call_next(request)
        if request.cookies.get("sg_session") != cookie:
            response.set_cookie(
                "sg_session", cookie, httponly=True, samesite="lax", max_age=86400 * 90
            )
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["Content-Security-Policy"] = (
            f"default-src 'self'; script-src 'self' 'nonce-{request.state.csp_nonce}'; "
            f"style-src 'self' 'nonce-{request.state.csp_nonce}'; "
            "img-src 'self' data: https://*.scdn.co https://*.spotifycdn.com https://*.fbcdn.net; "
            "font-src 'self'; connect-src 'self'; frame-ancestors 'none'; "
            "base-uri 'self'; form-action 'self'"
        )
        response.headers["Cache-Control"] = "no-store"
        return response

    def render(request, template, **values):
        current_navigation = navigation(
            request.url.path, preview_kind=getattr(values.get("preview"), "kind", None)
        )
        wizard_context = None
        with database.session() as session:
            genres = list(session.scalars(select(Genre).order_by(Genre.name)))
            taxonomy_version = revision(session)["taxonomy"]
            current_wizard = current_navigation.get("wizard")
            if current_wizard:
                from app.wizard import context as selection_context, remember

                wizard_context = selection_context(session)
                primary_templates = {
                    "library.html",
                    "analysis.html",
                    "languages.html",
                    "genres.html",
                    "genre.html",
                    "calibration.html",
                    "tracks.html",
                    "wizard_playlists.html",
                }
                if (
                    template in primary_templates
                    and request.method == "GET"
                    and not service.work_lock.locked()
                ):
                    remember(session, current_wizard["current"][0], request.url.path)
        context = {
            "request": request,
            "csrf": request.state.csrf,
            "csp_nonce": request.state.csp_nonce,
            "genres": genres,
            "genre_map": {genre.id: genre for genre in genres},
            "languages": LANGUAGES,
            "statuses": STATUS,
            "outcomes": OUTCOMES,
            "lastfm_mode": settings.lastfm_mode,
            "evidence_fresh": fresh,
            "connected": spotify.connected,
            "taxonomy_revision": taxonomy_version,
            "busy": service.work_lock.locked() and not service.edit_owner.get(),
            "review_available": service.review_available,
            "review_reasons": REVIEW_REASONS,
            "review_category": review_category,
            "review_token": review_token,
            **current_navigation,
            "wizard_context": wizard_context,
            "flash": request.query_params.get("message", ""),
            **values,
        }
        return templates.TemplateResponse(
            request=request, name=template, context=context
        )

    def redirect(path, message=""):
        return RedirectResponse(
            path
            + (
                ("&" if "?" in path else "?") + urlencode({"message": message})
                if message
                else ""
            ),
            status_code=303,
        )

    def public_error(request, message, status):
        if request.url.path.startswith(
            "/api/"
        ) or "application/json" in request.headers.get("accept", ""):
            return JSONResponse({"error": message}, status_code=status)
        response = render(request, "error.html", message=message)
        response.status_code = status
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request, error):
        return public_error(
            request,
            "Há dados inválidos ou incompletos nesta solicitação. Confira os campos e tente novamente.",
            422,
        )

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request, error):
        messages = {
            401: "É necessário conectar sua conta novamente em Configurações.",
            403: "A solicitação não foi autorizada. Atualize a página e tente novamente.",
            404: "Esta página ou conteúdo não está disponível. Confira o endereço ou volte à visão geral.",
            405: "Esta ação não está disponível neste endereço. Atualize a página e tente novamente.",
            429: "O limite de consultas foi atingido. Aguarde um pouco antes de tentar novamente.",
        }
        response = public_error(
            request,
            messages.get(
                error.status_code,
                "Não foi possível concluir a solicitação. Atualize a página e tente novamente.",
            ),
            error.status_code,
        )
        if error.headers:
            response.headers.update(error.headers)
        return response

    @app.exception_handler(Exception)
    async def unexpected_error(request, error):
        logging.getLogger(__name__).error(
            "Falha ao processar %s", request.url.path, exc_info=error
        )
        return public_error(
            request,
            "O sistema encontrou um erro ao processar a solicitação. Tente novamente em alguns instantes. Se continuar, consulte o log do sistema.",
            500,
        )

    @app.exception_handler(ValueError)
    async def bad_input(request, error):
        if request.url.path.startswith("/api/"):
            return JSONResponse({"error": str(error)}, status_code=400)
        response = render(request, "error.html", message=str(error))
        response.status_code = 400
        return response

    @app.exception_handler(IntegrityError)
    async def duplicate_input(request, error):
        response = render(
            request,
            "error.html",
            message="Esse nome ou identificador já está em uso. Confira os dados e tente novamente.",
        )
        response.status_code = 409
        return response

    @app.get("/components", response_class=HTMLResponse)
    def components(request: Request):
        return render(
            request, "components.html", dashboard=dashboard_view(service.dashboard())
        )

    @app.get("/components/preview/{state}", response_class=HTMLResponse)
    def component_preview(request: Request, state: str):
        if state not in {"loading", "error", "empty"}:
            raise ValueError("Componente não encontrado.")
        return render(request, "_component_preview.html", state=state)

    @app.get("/health")
    def health():
        return {
            "status": "ok",
            "version": 1,
            "runtime_id": app_env("RUNTIME_ID"),
        }

    @app.get("/", response_class=HTMLResponse)
    def dashboard(request: Request, tab: str = "overview"):
        tab = "analysis" if tab == "statistics" else tab
        if tab not in {"overview", "library", "genres", "analysis", "enrichment"}:
            raise ValueError(
                "Selecione Visão geral, Biblioteca, Gêneros, Progresso ou Fontes e tags."
            )
        stats = service.dashboard()
        return render(
            request,
            "dashboard.html",
            stats=stats,
            selected_tab=tab,
            dashboard=dashboard_view(stats),
        )

    @app.get("/api/progress")
    def progress(analysis: bool = False):
        data = service.dashboard()
        data["dashboard"] = dashboard_view(data)
        if analysis:
            with database.session() as session:
                data["analysis_flow"] = analysis_flow(session, data)
        from app.language_flow import language_flow

        data["language_flow"] = language_flow(
            data.get("execution", {}), busy=data.get("busy", False), job=data.get("job")
        )
        job = data.pop("job")
        data["genres"] = [
            {"id": genre.id, "name": genre.name} for genre in data["genres"]
        ]
        data["playlists"] = [
            {
                "id": item.id,
                "name": item.name,
                "state": item.state,
                "enabled": item.enabled,
                "synced_at": item.synced_at,
            }
            for item in data["playlists"]
        ]
        data["job"] = (
            {
                key: getattr(job, key)
                for key in (
                    "id",
                    "kind",
                    "state",
                    "stage",
                    "processed",
                    "total",
                    "failures",
                    "message",
                )
            }
            if job
            else None
        )
        return data

    @app.get("/analysis/select")
    @app.get("/library")
    def library_page(request: Request):
        with database.session() as session:
            cached = get_setting(session, "available_playlists")
            catalog_total = session.scalar(
                select(func.count())
                .select_from(Track)
                .where(Track.local.is_(False), Track.uri.startswith("spotify:track:"))
            )
        if (
            spotify.connected
            and not has_owner_metadata(cached)
            and not service.work_lock.locked()
        ):
            with service.editing():
                refresh_library_data()
        sources = service.library()
        current_playlists = [
            item
            for item in sources
            if item["id"] != "liked" and not item.get("unavailable")
        ]
        return render(
            request,
            "library.html",
            sources=sources,
            source_group_counts={
                "personal": sum(item["source_group"] == "personal" for item in sources),
                "external": sum(item["source_group"] == "external" for item in sources),
                "all": len(sources),
            },
            catalog_total=catalog_total,
            external_playlist_total=sum(
                item["source_group"] == "external" for item in current_playlists
            ),
            unknown_playlist_total=sum(
                item["source_group"] == "unknown" for item in current_playlists
            ),
        )

    @app.get("/analysis/select/tracks")
    def select_tracks_popup(request: Request, q: str = "", page: int = 1):
        q = q.strip()[:200]
        with database.session() as session:
            query = (
                catalog_query(session, q=q)
                .where(Track.local.is_(False), Track.uri.startswith("spotify:track:"))
                .order_by(None)
                .order_by(func.lower(Track.title), Track.uri)
            )
            total = session.scalar(select(func.count()).select_from(query.subquery()))
            pages = max(1, (total + 49) // 50)
            page = max(1, min(page, pages))
            tracks = list(session.scalars(query.offset((page - 1) * 50).limit(50)))
            covers = album_images(session, [t.uri for t in tracks])
        return render(
            request,
            "_selection_tracks.html",
            tracks=tracks,
            covers=covers,
            q=q,
            page=page,
            pages=pages,
            total=total,
        )

    @app.post("/analysis/select/tracks")
    async def select_individual_tracks(request: Request):
        form = await request.form()
        chosen = sorted(set(form.getlist("uris")))
        if not chosen or len(chosen) > 10000:
            raise ValueError("Selecione de uma a 10.000 músicas já importadas.")
        with service.editing(), database.session() as session:
            available = set(
                session.scalars(
                    select(Track.uri).where(
                        Track.uri.in_(chosen),
                        Track.local.is_(False),
                        Track.uri.startswith("spotify:track:"),
                    )
                )
            )
            if set(chosen) != available:
                raise ValueError(
                    "Algumas músicas não estão mais disponíveis no catálogo. Confira a seleção novamente."
                )
            set_setting(session, "analysis_wizard_selection", {"uris": chosen})
        return redirect(
            "/analysis",
            f"{len(chosen)} músicas selecionadas. A busca de dados ainda não foi iniciada.",
        )

    @app.post("/analysis/use-catalog")
    def use_existing_catalog(request: Request):
        service.require_idle()
        with database.session() as session:
            uris = list(session.scalars(select(Track.uri)))
            if not uris:
                raise ValueError("Importe músicas para continuar.")
            set_setting(session, "analysis_wizard_selection", {"uris": uris})
        return redirect("/analysis")

    @app.get("/library/source/{source_id}")
    def source_popup(
        request: Request, source_id: str, offset: int = 0, selection_only: bool = False
    ):
        item = next(
            (item for item in service.library() if item["id"] == source_id), None
        )
        if item is None:
            raise ValueError("Origem não encontrada. Atualize sua biblioteca.")
        offset = max(0, min(offset, 1000000))
        with database.session() as session:
            catalog = {track.uri: track for track in session.scalars(select(Track))}
            if spotify.connected and not item.get("unavailable"):
                path = (
                    "me/tracks"
                    if source_id == "liked"
                    else f"playlists/{spotify.identifier(source_id)}/items"
                )
                result = spotify.read(path, params={"limit": 50, "offset": offset})
                entries = [
                    entry.get("item") or entry.get("track") or {}
                    for entry in result.get("items", [])
                ]
                rows = [
                    {
                        "uri": entry.get("uri", ""),
                        "title": entry.get("name", "Faixa indisponível"),
                        "artists": ", ".join(
                            artist.get("name", "")
                            for artist in metadata(entry).get("artists", [])
                        ),
                        "album": (entry.get("album") or {}).get("name", ""),
                        "image": metadata(entry).get("image", ""),
                        "catalogued": entry.get("uri") in catalog,
                    }
                    for entry in entries
                    if entry.get("uri", "").startswith("spotify:track:")
                ]
                total = result.get("total", len(rows))
            else:
                query = catalog_query(session, source=source_id)
                total = session.scalar(
                    select(func.count()).select_from(query.subquery())
                )
                local_tracks = list(session.scalars(query.offset(offset).limit(50)))
                covers = album_images(session, [track.uri for track in local_tracks])
                rows = [
                    {
                        "uri": track.uri,
                        "title": track.title,
                        "artists": track.artist_names,
                        "album": track.album,
                        "image": covers.get(track.uri, ""),
                        "catalogued": True,
                    }
                    for track in local_tracks
                ]
        return render(
            request,
            "_source_popup.html",
            selection_only=selection_only,
            source=item,
            rows=rows,
            total=total,
            offset=offset,
        )

    @app.get("/music-details")
    def music_popup(request: Request, uri: str):
        with database.session() as session:
            track = session.get(Track, uri)
            imported = track is not None
            if track is None:
                if not uri.startswith("spotify:track:"):
                    raise ValueError("Faixa não encontrada no catálogo.")
                entry = spotify.read(
                    "tracks/" + spotify.identifier(uri.rsplit(":", 1)[-1])
                )
                values = {
                    "title": "Faixa sem título",
                    "artists": [],
                    "album": "",
                    "album_date": "",
                    "duration_ms": 0,
                    "isrc": "",
                    **metadata(entry),
                }
                values.pop("image", None)
                track = Track(
                    uri=uri,
                    **values,
                    language="und",
                    genre_id=None,
                    status="pending",
                    reason="Importe esta faixa a partir da biblioteca para iniciar a classificação.",
                    suggestions=[],
                )

            evidence = list(
                session.scalars(select(Evidence).where(Evidence.track_uri == uri))
            )
        spotify_id = (
            uri.rsplit(":", 1)[-1] if uri.startswith("spotify:track:") else None
        )
        if spotify_id:
            spotify.identifier(spotify_id)
        return render(
            request,
            "_music_popup.html",
            track=track,
            imported=imported,
            evidence=evidence,
            spotify_id=spotify_id,
            cover=(
                next(
                    (
                        item.payload.get("image", "")
                        for item in evidence
                        if item.provider == "spotify-album"
                    ),
                    "",
                )
                if imported
                else metadata(entry).get("image", "")
            ),
        )

    @app.get("/analysis/start")
    def analysis_start(request: Request):
        return redirect(
            "/analysis" if service.work_lock.locked() else "/analysis/select"
        )

    @app.get("/analysis/resume")
    def analysis_resume(request: Request):
        from app.wizard import resume_path

        with database.session() as session:
            target = resume_path(session)
        return redirect("/analysis" if service.work_lock.locked() else target)

    @app.get("/analysis")
    def analysis_page(request: Request):
        from app.language_flow import language_flow

        stats = service.dashboard()
        with database.session() as session:
            report = (
                get_setting(session, "report:" + stats["job"].id)
                if stats["job"]
                else None
            )
            flow = analysis_flow(session, stats)
            selected_providers = get_setting(
                session,
                "analysis_source_preferences",
                {"providers": list(DEFAULT_ANALYSIS_PROVIDERS)},
            ).get("providers", list(DEFAULT_ANALYSIS_PROVIDERS))
            from app.title_language import title_candidates

            wizard_selection = get_setting(session, "analysis_wizard_selection")
            _, title_preview = title_candidates(session, selection=wizard_selection)
            from app.source_catalog import source_catalog
            from app.analysis import selected_tracks

            wizard_count = (
                len(
                    list(
                        session.scalars(
                            selected_tracks(select(Track.uri), wizard_selection)
                        )
                    )
                )
                if wizard_selection is not None
                else 0
            )
            sources_info = source_catalog(session)
        return render(
            request,
            "analysis.html",
            wizard_count=wizard_count,
            wizard_selected=wizard_selection is not None,
            sources_info=sources_info,
            stats=stats,
            flow=flow,
            selected_providers=selected_providers,
            language_flow=language_flow(
                stats.get("execution", {}),
                busy=stats.get("busy", False),
                job=stats.get("job"),
            ),
            title_preview=title_preview,
            report_ready=bool(report),
            provider_health=service.provider_health(),
            analysis_providers={
                name: provider_labels(settings)[name] for name in PROVIDERS
            },
        )

    @app.get("/analysis/report/{job_id}")
    def analysis_report(request: Request, job_id: str):
        if not re.fullmatch(r"[a-f0-9]{32}", job_id):
            raise ValueError("Sessão inválida.")
        with database.session() as session:
            report = get_setting(session, "report:" + job_id)
        if not report:
            raise ValueError("O resumo estará disponível após a conclusão da análise.")
        return render(request, "analysis_report.html", report=report)

    @app.get("/insights")
    def insights_page(request: Request):
        return redirect("/?tab=statistics")

    def filtered_uris(form):
        try:
            filters = json.loads(form.get("filters", "{}"))
        except ValueError:
            raise ValueError("Filtros inválidos.") from None
        if (
            not isinstance(filters, dict)
            or set(filters)
            - {"q", "status", "genre", "language", "source", "review_reason"}
            or any(
                not isinstance(value, str) or len(value) > 500
                for value in filters.values()
            )
        ):
            raise ValueError("Filtros inválidos.")
        with database.session() as session:
            query = catalog_query(session, **filters)
            if form.get("return_to", "").startswith("/analysis/"):
                from app.analysis import selected_tracks

                query = selected_tracks(
                    query, get_setting(session, "analysis_wizard_selection")
                )
            return [track.uri for track in session.scalars(query)]

    @app.post("/jobs/{kind}")
    async def start_job(request: Request, kind: str):
        form = await request.form()
        if kind not in {"import", "classify", "diagnose"}:
            raise ValueError(
                "Use uma prévia confirmada para sincronizar playlists ou limpar curtidas."
            )
        service.require_idle()
        selection = None
        selected_language_task = ""
        collect_only = form.get("collect_only") == "1"
        import_only = form.get("import_only") == "1"
        title_fallback = form.get("title_fallback") == "1"
        title_limit = (
            int(form["title_fallback_limit"])
            if title_fallback and form.get("title_fallback_limit")
            else None
        )
        force = form.get("force") == "1"
        providers = (
            form.getlist("providers") if form.get("providers_present") == "1" else None
        )
        scope = (
            "filtered"
            if form.get("all_filtered") == "1"
            else form.get("scope", "defaults")
        )
        if scope == "sources":
            with database.session() as session:
                allowed = {
                    item["id"]
                    for item in get_setting(
                        session, "available_playlists", {"items": []}
                    )["items"]
                } | {"liked"}
            selection = choose_sources(
                form.get("source_mode", "selected"),
                form.getlist("sources"),
                allowed - {"liked"},
                kind == "import",
            )
            with database.session() as session:
                set_setting(session, "sources", selection)
        elif scope == "wizard":
            with database.session() as session:
                selection = get_setting(session, "analysis_wizard_selection")
            if selection is None:
                raise ValueError(
                    "Escolha as músicas na Biblioteca antes de iniciar esta etapa."
                )
        elif scope == "filtered":
            selection = {"uris": filtered_uris(form)}
        elif scope == "selected_tracks":
            selection = {"uris": form.getlist("uris")}
            if not selection["uris"]:
                raise ValueError("Selecione ao menos uma música.")
        elif scope == "resume":
            with database.session() as session:
                previous = session.scalar(
                    select(Job)
                    .where(Job.kind.in_(["import", "classify"]))
                    .order_by(Job.created_at.desc())
                )
                execution = (
                    get_setting(session, "job:" + previous.id, {}) if previous else {}
                )
            import_only = import_only or execution.get("import_only", False)
            title_fallback = title_fallback or execution.get("title_fallback", False)
            if title_limit is None:
                title_limit = execution.get("title_fallback_limit")
            selection = execution.get("selection")
            if providers is None:
                providers = list(execution.get("providers", {})) or None
            selected_language_task = execution_language_task(execution)
            collect_only = (
                False
                if selected_language_task
                else collect_only or execution.get("collect_only", False)
            )
            if selected_language_task:
                force = selected_language_task not in {"search", "complete"}
                providers = [TASK_PROVIDERS[selected_language_task]]
                previous_uris = set((selection or {}).get("uris", []))
                with database.session() as session:
                    queue = language_queue(session)
                    task = selected_language_task
                    uris = [
                        track.uri
                        for track in queue.get(task, queue["unresolved"])
                        if track.uri in previous_uris
                    ]
                if not uris:
                    return redirect(
                        "/languages",
                        "As análises de idioma desta seleção já foram atualizadas.",
                    )
                selection = {"uris": uris}
            if (
                previous
                and previous.kind == "import"
                and execution.get("phase") == "import"
            ):
                kind = "import"
        elif scope not in {"all", "defaults"}:
            raise ValueError("Seleção de análise inválida.")
        if collect_only and providers is not None and not selected_language_task:
            providers = resolve_providers(providers)
            with database.session() as session:
                set_setting(
                    session,
                    "analysis_source_preferences",
                    {"providers": list(providers)},
                )
        service.start(
            kind,
            force=force,
            selection=selection,
            providers=providers,
            language_task=selected_language_task,
            collect_only=collect_only,
            import_only=import_only,
            title_fallback=title_fallback,
            title_fallback_limit=title_limit,
        )
        return redirect(
            "/analysis", "Sessão iniciada. Acompanhe as faixas e fontes abaixo."
        )

    @app.post("/jobs/{job_id}/stop")
    def stop_job(job_id: str):
        service.request_stop(job_id)
        return redirect(
            "/analysis",
            "Parada solicitada. As consultas já enviadas serão concluídas com segurança.",
        )

    @app.post("/jobs/{job_id}/sources/{provider}/stop")
    def stop_source(job_id: str, provider: str):
        service.stop_source(job_id, provider)
        return redirect(
            "/analysis", "Fonte pausada para esta sessão. As demais continuam."
        )

    @app.get("/tracks/export.csv")
    def export_catalog(
        q: str = "",
        status: str = "",
        genre: str = "",
        language: str = "",
        source: str = "",
        review_reason: str = "",
    ):
        with database.session() as session:
            report = catalog_csv(
                session,
                q=q,
                status=status,
                genre=genre,
                language=language,
                source=source,
                review_reason=review_reason,
            )
        return Response(
            report,
            media_type="text/csv",
            headers={
                "Content-Disposition": 'attachment; filename="genrefi-catalogo.csv"'
            },
        )

    @app.get("/analysis/classification")
    @app.get("/analysis/review")
    @app.get("/analysis/confirmations")
    @app.get("/tracks")
    def tracks(
        request: Request,
        q: str = "",
        status: str = "",
        genre: str = "",
        language: str = "",
        page: int = 1,
        source: str = "",
        review_reason: str = "",
    ):
        page = max(page, 1)
        catalog_mode = {
            "/analysis/classification": "classification",
            "/analysis/review": "review",
            "/analysis/confirmations": "confirmations",
        }.get(request.url.path, "catalog")
        if "status" not in request.query_params:
            status = {"review": "review", "confirmations": "confirmed"}.get(
                catalog_mode, status
            )
        with database.session() as session:
            query = catalog_query(
                session,
                q=q,
                status=status,
                genre=genre,
                language=language,
                source=source,
                review_reason=review_reason,
            )
            if catalog_mode in {"classification", "review", "confirmations"}:
                from app.analysis import selected_tracks

                query = selected_tracks(
                    query, get_setting(session, "analysis_wizard_selection")
                )
            total = session.scalar(select(func.count()).select_from(query.subquery()))
            items = list(session.scalars(query.offset((page - 1) * 100).limit(100)))
            covers = album_images(session, [item.uri for item in items])
            fixed_count = session.scalar(
                select(func.count()).select_from(CatalogDecision)
            )
            cataloguing_last_run = get_setting(session, "cataloguing_last_run", {})
        return render(
            request,
            "tracks.html",
            catalog_mode=catalog_mode,
            catalog_path=request.url.path,
            catalog_title={
                "classification": "Classificação automática",
                "review": "Revisão manual",
                "confirmations": "Confirmações",
            }.get(catalog_mode, "Catálogo"),
            tracks=items,
            covers=covers,
            fixed_count=fixed_count,
            cataloguing_last_run=cataloguing_last_run,
            total=total,
            page=page,
            q=q,
            selected_status=status,
            selected_genre=genre,
            selected_language=language,
            selected_source=source,
            selected_review_reason=review_reason,
            sources=service.library(),
            catalog_filters={
                "q": q,
                "status": status,
                "genre": genre,
                "language": language,
                "source": source,
                "review_reason": review_reason,
            },
        )

    @app.get("/track/{uri:path}")
    def track_detail(request: Request, uri: str):
        with database.session() as session:
            track = session.get(Track, uri)
            if track is None:
                raise ValueError("Faixa não encontrada.")
            evidence = list(
                session.scalars(select(Evidence).where(Evidence.track_uri == uri))
            )
            attempts = list(
                session.scalars(
                    select(SourceAttempt)
                    .where(SourceAttempt.track_uri == uri)
                    .order_by(SourceAttempt.id.desc())
                    .limit(30)
                )
            )
            origins = list(
                session.scalars(select(Origin).where(Origin.track_uri == uri))
            )
            catalog_decision = session.get(CatalogDecision, uri)
        return render(
            request,
            "track.html",
            track=track,
            evidence=evidence,
            origins=origins,
            attempts=attempts,
            catalog_decision=catalog_decision,
        )

    @app.post("/track/{uri:path}")
    async def confirm_track(request: Request, uri: str):
        form = await request.form()
        if not form.get("review_token"):
            raise ValueError("Atualize a ficha da faixa antes de confirmar.")
        await run_in_threadpool(
            service.confirm,
            uri,
            form.get("genre_id", ""),
            form.get("language", ""),
            form.get("manual_date", ""),
            form.get("evidence_url", ""),
            token=form.get("review_token"),
        )
        return redirect(
            "/track/" + quote(uri, safe=""),
            "Classificação confirmada e preservada para as próximas sessões.",
        )

    @app.post("/tracks/language")
    async def set_languages(request: Request):
        form = await request.form()

        def apply_languages():
            with service.reviewing():
                uris = (
                    filtered_uris(form)
                    if form.get("all_filtered") == "1"
                    else form.getlist("uris")
                )
                if form.get("return_to") == "/languages":
                    with database.session() as session:
                        uris = list(
                            session.scalars(
                                select(Track.uri).where(
                                    Track.uri.in_(uris),
                                    Track.local.is_(False),
                                    ~Track.uri.startswith("spotify:local:"),
                                )
                            )
                        )
                service.set_languages(
                    uris,
                    form.get("language", ""),
                )

        await run_in_threadpool(apply_languages)
        return redirect(
            (
                form.get("return_to")
                if form.get("return_to")
                in {
                    "/languages",
                    "/analysis/review",
                    "/analysis/confirmations",
                    "/analysis/classification",
                }
                else "/tracks"
            ),
            "Idioma aplicado às faixas em revisão. As evidências salvas foram reavaliadas.",
        )

    @app.post("/catalog/classify-cached")
    async def classify_cached(request: Request):
        form = await request.form()

        def apply_cached():
            with service.reviewing():
                if form.get("scope") == "selected_tracks":
                    uris = (
                        filtered_uris(form)
                        if form.get("all_filtered") == "1"
                        else form.getlist("uris")
                    )
                    if not uris:
                        raise ValueError(
                            "Selecione ao menos uma música para classificar."
                        )
                    selection = {"uris": uris}
                else:
                    selection = (
                        {"uris": filtered_uris(form)} if form.get("filters") else None
                    )
                return service.classify_cached(
                    selection, seal=True, refresh=form.get("refresh") == "1"
                )

        summary = await run_in_threadpool(apply_cached)
        return redirect(
            (
                form.get("return_to")
                if form.get("return_to")
                in {
                    "/",
                    "/analysis/review",
                    "/analysis/confirmations",
                    "/analysis/classification",
                }
                else "/tracks"
            ),
            f"{summary['evaluated']} faixas avaliadas; {summary['fixed']} classificações fixadas ou preservadas nesta seleção; {summary['changed']} atualizadas. Sem novas consultas."
            + (
                f" {summary['reused_recordings']} idiomas reaproveitados de gravações idênticas."
                if summary.get("reused_recordings")
                else ""
            ),
        )

    @app.get("/analysis/genres")
    @app.get("/genres")
    def genres_page(request: Request):
        with database.session() as session:
            proposals = list(
                session.scalars(select(Proposal).where(Proposal.state == "pending"))
            )
        return render(request, "genres.html", proposals=proposals)

    @app.get("/genres/new")
    def new_genre(request: Request):
        return render(request, "genre.html", genre=None)

    @app.get("/genres/{genre_id}")
    def edit_genre(request: Request, genre_id: str):
        with database.session() as session:
            genre = session.get(Genre, genre_id)
            if not genre:
                raise ValueError("Gênero não encontrado.")
        return render(request, "genre.html", genre=genre)

    @app.post("/genres/save")
    @local_edit
    async def save_genre(request: Request):
        service.require_idle()
        form = await request.form()
        key = form.get("id") or re.sub(
            r"[^a-z0-9]+", "-", normalize(form.get("name", ""))
        ).strip("-")
        if not key:
            raise ValueError("Informe um identificador válido.")
        with database.session() as session:
            genres = {item.id: item for item in session.scalars(select(Genre))}
            genre = genres.get(key)
            if genre and form.get("version") != str(genre.version):
                raise ValueError(
                    "O perfil mudou em outra página. Atualize antes de salvar."
                )
            if genre is None:
                genre = Genre(id=key, version=0)
                session.add(genre)
            genre.name = form.get("name", "").strip()
            genre.description = form.get("description", "").strip()
            genre.languages = form.getlist("languages")
            genre.aliases = sorted(
                {
                    normalize(item)
                    for item in form.get("aliases", "").splitlines()
                    if item.strip()
                }
            )
            genre.parents = form.getlist("parents")
            genre.dominant = form.get("dominant") or None
            genre.archived = form.get("archived") == "1"
            if genre.archived and any(
                key in item.parents and not item.archived for item in genres.values()
            ):
                raise ValueError(
                    "Arquive ou reconfigure os subgêneros ativos antes de arquivar esse pai."
                )
            validate_profile(genre, genres)
            genre.version += 1
            database.backup()
            bump(session, taxonomy=True)
        return redirect(
            "/genres",
            "Perfil salvo. As classificações automáticas serão reavaliadas na próxima análise.",
        )

    @app.post("/proposals/{proposal_id}/{action}")
    @local_edit
    async def proposal_action(request: Request, proposal_id: int, action: str):
        service.require_idle()
        form = await request.form()
        if action not in ("approve", "dismiss"):
            raise ValueError("Ação inválida.")
        if action == "approve":
            calibration.approve(proposal_id, form.get("revision"), form.get("trial_id"))
        else:
            with database.session() as session:
                proposal = session.get(Proposal, proposal_id)
                if not proposal or proposal.state != "pending":
                    raise ValueError("Sugestão indisponível.")
                proposal.state = "dismiss"
        return redirect("/genres", "Sugestão processada.")

    @app.get("/proposals/{proposal_id}")
    @local_edit
    def proposal_preview(request: Request, proposal_id: int):
        proposal, changes, examples, current_revision = service.proposal_impact(
            proposal_id
        )
        with database.session() as session:
            trial, trial_valid = calibration.latest(session, proposal_id)
        return render(
            request,
            "proposal.html",
            trial=trial,
            trial_valid=trial_valid,
            proposal=proposal,
            changes=changes,
            examples=examples,
            current_revision=current_revision,
        )

    @app.get("/playlists")
    def playlists_page(request: Request):
        with database.session() as session:
            items = list(session.scalars(select(Playlist).order_by(Playlist.name)))
        return render(request, "playlists.html", playlists=items)

    playlist_routes(app, service, render, redirect)

    @app.post("/preview/{kind}")
    @local_edit
    def prepare_preview(kind: str):
        if kind not in ("sync", "cleanup"):
            raise ValueError("Prévia desconhecida.")
        preview_id = (
            service.preview_sync() if kind == "sync" else service.preview_cleanup()
        )
        return redirect("/preview/" + preview_id)

    @app.get("/preview/{preview_id}")
    def preview_page(request: Request, preview_id: str):
        with database.session() as session:
            preview = session.get(Preview, preview_id)
            if preview is None:
                raise ValueError("Prévia não encontrada.")
            tracks = {item.uri: item for item in session.scalars(select(Track))}
        return render(request, "preview.html", preview=preview, tracks=tracks)

    @app.post("/execute/{preview_id}")
    def execute_preview(preview_id: str):
        with database.session() as session:
            preview = session.get(Preview, preview_id)
            if preview is None:
                raise ValueError("Prévia não encontrada.")
            kind = preview.kind
        service.start(kind, preview_id=preview_id)
        return redirect("/", "Operação confirmada. Acompanhe a execução pelo painel.")

    @app.get("/cleanup")
    def cleanup_page(request: Request):
        return render(request, "cleanup.html")

    @app.get("/settings")
    def settings_page(request: Request):
        with database.session() as session:
            sources = get_setting(session, "sources", {"liked": True, "playlists": []})
            available = get_setting(session, "available_playlists", {"items": []})[
                "items"
            ]
        backups = sorted(
            (settings.data_dir / "backups").glob("*.sqlite3"), reverse=True
        )
        checks = setup_checks(settings, spotify.connected, sources)
        return render(
            request,
            "settings.html",
            setup_checks=checks,
            setup_remaining=sum(check.required and not check.ready for check in checks),
            config=settings,
            sources=sources,
            available=available,
            backups=backups,
        )

    def refresh_library_data():
        profile = spotify.read("me")
        items = spotify.available_playlists()
        liked = spotify.read("me/tracks", params={"limit": 1})
        playlist_page = spotify.read("me/playlists", params={"limit": 1})
        normalized = [normalize_playlist(item) for item in items]
        with database.session() as session:
            set_setting(
                session, "available_playlists", {"items": normalized, "at": time.time()}
            )
            set_setting(session, "liked_total", {"total": liked.get("total")})
            set_setting(
                session, "playlist_total", {"total": playlist_page.get("total")}
            )
            account = get_setting(session, "account", {})
            set_setting(session, "account", profile_data(profile, account))

    @app.post("/account/refresh")
    @local_edit
    def refresh_account():
        service.require_idle()
        refresh_library_data()
        return redirect("/", "Perfil, curtidas e playlists atualizados do Spotify.")

    @app.post("/settings/refresh-playlists")
    @local_edit
    def refresh_playlists():
        service.require_idle()
        refresh_library_data()
        return redirect("/library", "Playlists e curtidas atualizadas.")

    @app.post("/settings/sources")
    @local_edit
    async def save_sources(request: Request):
        service.require_idle()
        form = await request.form()
        with database.session() as session:
            allowed = {
                item["id"]
                for item in get_setting(session, "available_playlists", {"items": []})[
                    "items"
                ]
            }
            selected = form.getlist("playlists")
            if not set(selected) <= allowed:
                raise ValueError("Atualize a lista de origens antes de salvar.")
            if form.get("liked") != "1" and not selected:
                raise ValueError("Selecione pelo menos uma origem.")
            set_setting(
                session,
                "sources",
                {"liked": form.get("liked") == "1", "playlists": selected},
            )
        return redirect("/settings", "Origens salvas para a próxima importação.")

    @app.get("/auth/start")
    @local_edit
    def auth_start(request: Request):
        service.require_idle()
        callback = urlparse(settings.redirect_uri)
        if not valid_callback(settings.redirect_uri):
            raise ValueError(
                "Configure uma URI de retorno HTTP local, por exemplo http://127.0.0.1:8000/auth/callback."
            )
        if request.headers.get("host") != callback.netloc:
            return RedirectResponse(
                f"{callback.scheme}://{callback.netloc}/auth/start", status_code=303
            )
        verifier, url = spotify.authorization()
        state = secrets.token_urlsafe(32)
        with database.session() as session:
            set_setting(
                session,
                "oauth:" + request.state.session_id,
                {"state": state, "verifier": verifier, "at": time.time()},
            )
        return RedirectResponse(
            url + "&" + urlencode({"state": state}), status_code=303
        )

    @app.get(callback_path)
    @local_edit
    def auth_callback(request: Request, code: str = "", state: str = ""):
        service.require_idle()
        key = "oauth:" + request.state.session_id
        with database.session() as session:
            flow = get_setting(session, key)
            if (
                not flow
                or not hmac.compare_digest(flow["state"], state)
                or time.time() - flow["at"] > 600
            ):
                raise ValueError(
                    "Autorização expirada ou inválida. Inicie a conexão novamente."
                )
            session.delete(session.get(Setting, key))
        if not code:
            raise ValueError("O Spotify não autorizou a conexão.")
        previous = spotify.tokens.read()
        try:
            spotify.exchange(code, flow["verifier"])
            me = spotify.read("me")
            with database.session() as session:
                account = get_setting(session, "account")
                if account and not same_account(account, me):
                    raise ValueError(
                        "Este catálogo pertence a outra conta. Use o fluxo de desconexão antes de trocar de conta."
                    )
                set_setting(
                    session,
                    "account",
                    profile_data(me, account),
                )
        except Exception:
            if previous:
                spotify.tokens.write(previous)
            else:
                spotify.tokens.clear()
            raise
        return redirect(
            "/library",
            "Conta conectada. Escolha as curtidas ou playlists para analisar.",
        )

    @app.post("/settings/backup")
    @local_edit
    def backup():
        service.require_idle()
        database.backup()
        return redirect("/settings", "Backup local criado.")

    @app.get("/backups/{name}")
    def download_backup(name: str):
        if (
            Path(name).name != name
            or not name.startswith("catalog-")
            or not name.endswith(".sqlite3")
        ):
            raise ValueError("Backup inválido.")
        path = settings.data_dir / "backups" / name
        if not path.is_file():
            raise ValueError("Backup não encontrado.")
        return FileResponse(path, filename=name, media_type="application/octet-stream")

    @app.post("/settings/restore")
    @local_edit
    async def restore(request: Request):
        service.require_idle()
        form = await request.form()
        if form.get("confirm") != "RESTAURAR":
            raise ValueError("Digite RESTAURAR para confirmar.")
        database.restore(form.get("name", ""))
        return redirect(
            "/settings",
            "Catálogo restaurado. Prepare uma nova prévia antes de sincronizar.",
        )

    @app.post("/auth/disconnect")
    @app.post("/settings/disconnect")
    @local_edit
    async def disconnect(request: Request):
        form = await request.form()
        if (
            request.url.path == "/settings/disconnect"
            and form.get("confirm") != "DESCONECTAR"
        ):
            raise ValueError(
                "Digite DESCONECTAR para confirmar a exclusão dos dados locais da conta."
            )
        service.clear_account()
        return redirect(
            "/",
            "Spotify desconectado. Todos os dados locais da conta e os backups foram removidos.",
        )

    from app.routes_wizard import wizard_routes

    app.include_router(wizard_routes(service, render, redirect))
    app.include_router(review_routes(service, render, redirect))
    app.include_router(tag_mapping_routes(service, render, redirect))
    app.include_router(enrichment_routes(service, render))
    app.include_router(dashboard_routes(service, render))
    app.include_router(language_routes(service, render, redirect))
    from app.routes_codex import codex_routes

    app.include_router(codex_routes(service, redirect))
    app.include_router(calibration_routes(calibration, render, redirect, local_edit))
    return app
