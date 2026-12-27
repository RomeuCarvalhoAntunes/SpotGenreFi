"""Autorização ChatGPT iniciada e acompanhada dentro da aplicação local."""

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from app.db import get_setting, set_setting
from app.evidence import SourceError
from app.language_llm import llm_pending


def codex_routes(service, redirect):
    router = APIRouter(prefix="/languages/codex")
    account = service.codex_account

    def response(value, status=200):
        return JSONResponse(
            value, status_code=status, headers={"Cache-Control": "no-store"}
        )

    @router.get("/status")
    async def status(models: bool = False):
        state = await run_in_threadpool(account.status)
        if models and state["connected"]:
            try:
                state["models"] = await run_in_threadpool(account.models)
            except SourceError as error:
                state["error"] = str(error)
        with service.db.session() as session:
            state["options"] = get_setting(session, "language_llm_options", {})
        return response(state)

    @router.post("/connect")
    async def connect(request: Request):
        await request.form()
        service.require_idle()
        try:
            return response(await run_in_threadpool(account.connect))
        except SourceError as error:
            return response({"error": str(error)}, 400)

    @router.post("/disconnect")
    async def disconnect(request: Request):
        await request.form()
        service.require_idle()
        try:
            await run_in_threadpool(account.disconnect)
            return response(
                {"connected": False, "login": None, "available": True, "error": ""}
            )
        except SourceError as error:
            return response({"error": str(error)}, 400)

    @router.post("/research")
    @router.post("/rescue")
    async def research(request: Request):
        form = await request.form()
        rescue = request.url.path.endswith("/rescue")
        selected_uris = set(form.getlist("uris"))
        title_fallback = form.get("title_fallback") == "1"
        title_limit = (
            int(form["title_fallback_limit"])
            if title_fallback and form.get("title_fallback_limit")
            else None
        )
        limit, model, effort = (
            form.get("limit", "10"),
            form.get("model", ""),
            form.get("effort", ""),
        )
        if limit not in {"10", "50", "all"}:
            raise ValueError("Selecione 10, 50 ou todas as faixas pendentes.")

        def start():
            with service.editing():
                if not account.status()["connected"]:
                    raise ValueError(
                        "Conecte sua conta ChatGPT nesta página antes de pesquisar."
                    )
                models = account.models()
                selected = next((m for m in models if m["id"] == model), None)
                if not selected or effort not in selected["efforts"]:
                    raise ValueError(
                        "Escolha um modelo e um nível de raciocínio disponíveis na sua conta."
                    )
                with service.db.session() as session:
                    from app.language_decisions import unresolved_query

                    pool = (
                        list(session.scalars(unresolved_query()))
                        if rescue
                        else llm_pending(session)
                    )
                    tracks = [
                        track
                        for track in pool
                        if not selected_uris or track.uri in selected_uris
                    ]
                    uris = [
                        t.uri
                        for t in (tracks if limit == "all" else tracks[: int(limit)])
                    ]
                    if not uris:
                        return 0
                    set_setting(
                        session,
                        "language_llm_options",
                        {"model": model, "effort": effort},
                    )
            # start adquire a janela exclusiva e valida novamente a disponibilidade.
            service.start(
                "classify",
                selection={"uris": uris},
                language_task="rescue" if rescue else "llm",
                title_fallback=title_fallback,
                title_fallback_limit=title_limit,
            )
            return len(uris)

        count = await run_in_threadpool(start)
        return redirect(
            "/analysis" if count else "/languages",
            (
                f"Pesquisando idiomas de {count} faixas com Codex. O idioma só será preenchido após conferência das fontes."
                if count
                else "As pesquisas elegíveis já foram concluídas; resultados salvos foram reutilizados."
            ),
        )

    return router
