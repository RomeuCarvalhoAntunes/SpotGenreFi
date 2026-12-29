"""Casos de uso e consistência entre catálogo local e Spotify."""

from collections import Counter, defaultdict
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
import threading
import time
from copy import deepcopy
import uuid
from types import SimpleNamespace

from sqlalchemy import delete, select

from app.classifier import classify
from app.analysis import Analyzer, selected_tracks
from app.cataloguing import (
    classify_saved,
    classify_track,
    review_token,
)
from app.providers import (
    PROVIDERS,
    LANGUAGE_PROVIDERS,
    DEFAULT_ANALYSIS_PROVIDERS,
    provider_labels,
    resolve_providers,
)
from app.jobs import OperationStopped, check_stop
from app.evidence import fresh, latest_attempts, OUTCOMES, FAILURES, save_result
from app.insights import dashboard_insights
from app.db import bump, get_setting, revision, set_setting
from app.domain import (
    catalogued,
    eligible,
    memberships,
    playlist_tracks,
    publicable,
    validate_date,
)
from app.models import (
    Evidence,
    LanguageDecision,
    CatalogDecision,
    SourceAttempt,
    Genre,
    Job,
    Origin,
    Playlist,
    Preview,
    Proposal,
    Track,
    utcnow,
)
from app.taxonomy import normalize
from app.importing import commit_snapshot
from app.track_data import album_images
from app.spotify import SpotifyHTTPError, spotify_image
from app.library_stats import library_totals
from app.dashboard_data import (
    library_preview,
    generated_genre_playlists,
    service_coverage,
    DASHBOARD_SERVICES,
    personal_language_ids,
    direct_lastfm_ids,
    has_date,
    is_spotify_track,
)
from app.playlist_builder import source_context


class Service:
    def __init__(self, database, spotify, enricher):
        self.db = database
        self.spotify = spotify
        self.enricher = enricher
        from app.codex_account import CodexAccount

        self.codex_account = CodexAccount(enricher.settings)
        self.work_lock = threading.Lock()
        self.cancel_event = threading.Event()
        self.spotify.cancel_event = self.enricher.cancel_event = self.cancel_event
        self.progress_lock = threading.RLock()
        self.running_job = None
        self.running_kind = None
        self.execution = {}
        self.last_execution_publish = 0.0
        self.last_progress_job = None
        self.last_progress_values = {}
        self.edit_owner = ContextVar("genrefi_edit", default=False)
        self.review_owner = ContextVar("genrefi_review", default=False)
        with self.db.session() as session:
            if not get_setting(session, "instance"):
                set_setting(session, "instance", {"id": uuid.uuid4().hex})

    def clear_account(self):
        """Desconectar remove todo o estado da conta; perfis de gênero são configuração."""
        from app.models import CalibrationSample, CalibrationItem, RuleTrial, Setting

        self.require_idle()
        with self.db.session() as session:
            for model in (
                RuleTrial,
                CalibrationItem,
                CalibrationSample,
                SourceAttempt,
                Evidence,
                LanguageDecision,
                CatalogDecision,
                Origin,
                Preview,
                Proposal,
                Job,
                Track,
                Playlist,
            ):
                session.execute(delete(model))
            for item in session.scalars(select(Setting)):
                if item.key not in {"schema_version", "revision", "instance"}:
                    session.delete(item)
            bump(session)
        self.spotify.tokens.clear()
        backups = self.db.directory / "backups"
        if backups.exists():
            for path in backups.iterdir():
                if path.is_file():
                    path.unlink()
        with self.progress_lock:
            self.execution = {}
            self.running_job = None
        self.cancel_event.clear()
        self.enricher.reset_sources()
        with self.enricher.discogs_lock:
            self.enricher.discogs_cache.clear()
            self.enricher.discogs_search_cache.clear()

    def cleanup_disconnected(self):
        if self.spotify.connected:
            return
        with self.db.session() as session:
            if not get_setting(session, "account"):
                return
        if not self.work_lock.acquire(blocking=False):
            self.cancel_event.set()
            return
        token = self.edit_owner.set(True)
        try:
            if not self.spotify.connected:
                self.clear_account()
        finally:
            self.edit_owner.reset(token)
            self.work_lock.release()

    def require_idle(self):
        if self.work_lock.locked() and not self.edit_owner.get():
            raise ValueError(
                "Aguarde a operação atual terminar antes de alterar o catálogo ou as regras."
            )

    @property
    def review_available(self):
        if self.work_lock.locked() and self.execution.get("language_task") in {
            "search",
            "complete",
            "direct",
            "llm",
            "web",
        }:
            return False
        return (
            not self.work_lock.locked()
            or self.running_kind == "classify"
            or (
                self.running_kind == "import"
                and self.execution.get("phase") == "classify"
            )
        )

    @contextmanager
    def reviewing(self):
        with self.db.operation_lock:
            if self.review_owner.get() or self.edit_owner.get():
                yield
                return
            owns_work = self.work_lock.acquire(blocking=False)
            if not owns_work and not self.review_available:
                raise ValueError(
                    "A revisão fica disponível após esta operação terminar."
                )
            token = self.review_owner.set(True)
            try:
                yield
            finally:
                self.review_owner.reset(token)
                if owns_work:
                    self.work_lock.release()

    @contextmanager
    def editing(self):
        if not self.work_lock.acquire(blocking=False):
            raise ValueError(
                "Aguarde a operação atual terminar antes de alterar o catálogo ou as regras."
            )
        token = self.edit_owner.set(True)
        try:
            yield
        finally:
            self.edit_owner.reset(token)
            self.work_lock.release()

    def start(
        self,
        kind,
        preview_id=None,
        force=False,
        selection=None,
        providers=None,
        *,
        language_task="",
        collect_only=False,
        import_only=False,
        title_fallback=False,
        title_fallback_limit=None,
    ):
        if kind not in {"import", "classify", "diagnose", "sync", "cleanup"}:
            raise ValueError("Operação desconhecida.")
        if import_only and kind != "import":
            raise ValueError("Importação isolada só pode ser usada na Biblioteca.")
        if import_only and title_fallback:
            raise ValueError("A importação não identifica idiomas.")
        if title_fallback and kind not in {"import", "classify"}:
            raise ValueError(
                "A regra do título só pode ser usada na análise de músicas."
            )
        if title_fallback_limit is not None and (
            type(title_fallback_limit) is not int
            or not 0 <= title_fallback_limit <= 10000
        ):
            raise ValueError("Quantidade inválida para a regra do título.")
        if collect_only and providers is None and not language_task:
            with self.db.session() as session:
                providers = get_setting(
                    session,
                    "analysis_source_preferences",
                    {"providers": list(DEFAULT_ANALYSIS_PROVIDERS)},
                ).get("providers", list(DEFAULT_ANALYSIS_PROVIDERS))
        providers = (
            LANGUAGE_PROVIDERS
            if language_task in {"complete", "search"}
            else (
                (
                    {
                        "direct": "wikidata_direct",
                        "llm": "codex_language",
                        "rescue": "codex_language",
                        "web": "vagalume_language",
                    }[language_task],
                )
                if language_task in {"direct", "llm", "web", "rescue"}
                else resolve_providers(providers)
            )
        )
        if import_only:
            providers = ()
        from app.language_tasks import TASK_PROVIDERS

        if language_task and (
            language_task not in TASK_PROVIDERS
            or (
                language_task not in {"complete", "search"}
                and providers != (TASK_PROVIDERS[language_task],)
            )
            or kind != "classify"
        ):
            raise ValueError(
                "Tarefa de idioma incompatível com as fontes selecionadas."
            )
        if not self.work_lock.acquire(blocking=False):
            raise ValueError("Já existe uma operação em andamento.")
        job_id = uuid.uuid4().hex
        self.cancel_event.clear()
        self.enricher.reset_sources()
        self.running_job = job_id
        self.running_kind = kind
        self.execution = {
            "selection": selection,
            "language_task": language_task,
            "collect_only": bool(collect_only),
            "import_only": bool(import_only),
            "title_fallback": bool(title_fallback),
            "title_fallback_limit": title_fallback_limit,
            "providers": {
                name: {"state": "ready", "done": 0, "errors": 0}
                for name in (() if import_only else (providers or PROVIDERS))
            },
            "active": {},
            "stop_requested": False,
        }
        try:
            with self.db.session() as session:
                session.add(Job(id=job_id, kind=kind))
                set_setting(session, "job:" + job_id, self.execution)
            self.last_execution_publish = time.monotonic()
        except Exception:
            self.work_lock.release()
            raise
        worker = threading.Thread(
            target=self._run,
            args=(job_id, kind, preview_id, force, selection, providers),
            daemon=True,
        )
        worker.start()
        return job_id

    def _run(self, job_id, kind, preview_id, force, selection, providers):
        was_connected = self.spotify.connected
        self.spotify.context.cancel_event = self.cancel_event
        self.spotify.context.report = (
            (lambda state, message: self.api_event("spotify", state, message))
            if kind in {"import", "classify"}
            else None
        )
        try:
            if kind == "import":
                with self.progress_lock:
                    self.execution["phase"] = "import"
                    self._publish_execution()
                self.import_library(job_id, selection)
                if not self.execution.get("import_only"):
                    with self.progress_lock:
                        self.execution["phase"] = (
                            "collect"
                            if self.execution.get("collect_only")
                            else "classify"
                        )
                        self._publish_execution()
                    scope = self.execution.get("selection")
                    self.enrich_and_classify(job_id, force, scope, providers)
            elif kind == "classify":
                if self.execution.get("language_task") == "search":
                    from app.language_pipeline import LanguagePipeline

                    LanguagePipeline(self, job_id, selection).run()
                elif self.execution.get("language_task") == "web":
                    from app.language_web import WebLanguageWorkflow

                    WebLanguageWorkflow(self, job_id, selection).run()
                elif self.execution.get("language_task") == "rescue":
                    from app.language_rescue import LanguageRescueWorkflow

                    LanguageRescueWorkflow(self, job_id, selection).run()
                elif self.execution.get("language_task") == "llm":
                    from app.language_llm import LLMLanguageWorkflow

                    LLMLanguageWorkflow(self, job_id, selection).run()
                elif self.execution.get("language_task") == "direct":
                    from app.language_direct import DirectLanguageWorkflow

                    DirectLanguageWorkflow(self, job_id, selection).run()
                elif self.execution.get("language_task") == "complete":
                    from app.language_workflow import LanguageWorkflow

                    LanguageWorkflow(self, job_id, selection).run()
                else:
                    self.enrich_and_classify(job_id, force, selection, providers)
            elif kind == "diagnose":
                with self.db.session() as session:
                    track = session.scalar(
                        select(Track)
                        .where(Track.local.is_(False))
                        .order_by(Track.isrc.desc(), Track.uri)
                        .limit(1)
                    )
                if track is None:
                    raise ValueError(
                        "Importe ao menos uma faixa real para verificar as fontes."
                    )
                Analyzer(
                    self,
                    job_id,
                    True,
                    {"uris": [track.uri]},
                    providers,
                    diagnostic=True,
                ).run()
            elif kind == "sync":
                self.execute_sync(preview_id, job_id)
            elif kind == "cleanup":
                self.execute_cleanup(preview_id, job_id)
            if (
                self.execution.get("title_fallback")
                and not self.execution.get("language_pipeline_finalized")
                and kind in {"import", "classify"}
            ):
                from app.title_language import apply_title_fallback

                apply_title_fallback(self, job_id)
            self.progress(
                job_id,
                state="done",
                stage="Concluído",
                message=(
                    "Músicas importadas. Avance para buscar tags, idiomas e datas."
                    if self.execution.get("import_only")
                    else (
                        "Dados atualizados. Revise os idiomas e calibre os critérios antes de classificar as músicas."
                        if self.execution.get("collect_only")
                        else "Sessão concluída. Confira o resumo e as pendências."
                    )
                ),
            )
            if kind in {"import", "classify"}:
                from app.analysis_report import build_report

                with self.db.session() as session:
                    set_setting(
                        session, "report:" + job_id, build_report(session, job_id)
                    )
        except OperationStopped:
            if preview_id:
                with self.db.session() as session:
                    preview = session.get(Preview, preview_id)
                    if preview:
                        preview.state = "interrupted"
            self.progress(
                job_id,
                state="stopped",
                stage="Parado",
                message="Sessão parada. As evidências e classificações concluídas foram preservadas.",
            )
        except Exception as error:
            message = (
                str(error)
                if isinstance(error, ValueError)
                else "A operação foi interrompida. Os dados salvos podem ser retomados."
            )
            self.progress(job_id, state="interrupted", message=message)
        finally:
            with self.progress_lock:
                self.execution["active"] = {}
                self._publish_execution()
            self.running_job = None
            self.running_kind = None
            self.spotify.context.cancel_event = self.spotify.idle_event
            self.spotify.context.report = None
            self.cancel_event.clear()
            try:
                if was_connected and not self.spotify.connected:
                    token = self.edit_owner.set(True)
                    try:
                        self.clear_account()
                    finally:
                        self.edit_owner.reset(token)
            finally:
                self.work_lock.release()

    def progress(self, job_id, **values):
        if not job_id:
            return
        with self.progress_lock:
            if self.last_progress_job != job_id:
                self.last_progress_values = {}
            if values and all(
                key in self.last_progress_values
                and self.last_progress_values[key] == value
                for key, value in values.items()
            ):
                return
            with self.db.session() as session:
                job = session.get(Job, job_id)
                for key, value in values.items():
                    setattr(job, key, value)
                job.updated_at = utcnow()
            self.last_progress_job = job_id
            self.last_progress_values.update(values)

    def _publish_execution(self, *, force=True):
        now = time.monotonic()
        if self.running_job and (force or now - self.last_execution_publish >= 0.5):
            with self.db.session() as session:
                set_setting(
                    session, "job:" + self.running_job, deepcopy(self.execution)
                )
            self.last_execution_publish = now

    def live_task(self, key, task):
        with self.progress_lock:
            if task is None:
                self.execution.setdefault("active", {}).pop(key, None)
            else:
                self.execution.setdefault("active", {})[key] = {
                    **task,
                    "started_at": utcnow(),
                    "state": "start",
                }
            self._publish_execution(force=False)

    def query_event(self, key, track, provider, state, message):
        with self.progress_lock:
            event = {
                "at": utcnow(),
                "uri": track.uri,
                "title": track.title,
                "provider": provider,
                "state": state,
                "message": message,
            }
            self.execution["events"] = (self.execution.get("events", []) + [event])[
                -200:
            ]
            active = self.execution.get("active", {}).get(key)
            if active:
                active["state"], active["message"] = state, message
            self._publish_execution(force=False)

    def api_event(self, provider, state, message):
        with self.progress_lock:
            event = {
                "at": utcnow(),
                "uri": "",
                "title": "Spotify",
                "provider": provider,
                "state": state,
                "message": message,
            }
            self.execution["events"] = (self.execution.get("events", []) + [event])[
                -200:
            ]
            self._publish_execution(force=False)

    def source_result(self, provider, state):
        with self.progress_lock:
            counter = self.execution.setdefault("providers", {}).setdefault(
                provider, {"state": "ready", "done": 0, "errors": 0}
            )
            counter["done"] += state == "done"
            if state == "done" and counter.get("state") == "waiting":
                counter.update(state="ready", reason="", retry_at=None)
            counter["errors"] += state == "error"
            counter["cached"] = counter.get("cached", 0) + (state == "cached")
            counter["skipped"] = counter.get("skipped", 0) + (
                state in {"skipped", "paused"}
            )
            counter["completed"] = sum(
                counter.get(key, 0) for key in ("done", "errors", "cached", "skipped")
            )
            if (
                counter.get("total") is not None
                and counter["completed"] >= counter["total"]
                and counter.get("state") != "paused"
            ):
                counter.update(state="done", retry_at=None)
            self._publish_execution(force=counter.get("state") == "done")

    def source_trace(self, provider, metadata):
        with self.progress_lock:
            counter = self.execution.get("providers", {}).get(provider)
            if counter is None:
                return
            responses = counter.setdefault("http_responses", {})
            for code, count in metadata.get("http_responses", {}).items():
                responses[code] = responses.get(code, 0) + count
            if metadata.get("requests"):
                counter["failed_steps"] = counter.get("failed_steps", 0) + metadata.get(
                    "failures", 0
                )

    def source_totals(self, total, providers=None):
        with self.progress_lock:
            counters = self.execution.setdefault("providers", {})
            for name in (tuple(counters) if providers is None else providers):
                counter = counters.setdefault(
                    name, {"state": "ready", "done": 0, "errors": 0}
                )
                counter["total"] = total
                if total == 0 and counter.get("state") != "paused":
                    counter["state"] = "done"
            self._publish_execution()

    def source_wait(self, provider, seconds, reason):
        import time

        with self.progress_lock:
            counter = self.execution.get("providers", {}).get(provider)
            if counter is not None and counter.get("state") != "paused":
                counter.update(
                    state="waiting", retry_at=time.time() + seconds, reason=reason
                )
                self._publish_execution()

    def request_stop(self, job_id):
        if job_id != self.running_job or not self.work_lock.locked():
            raise ValueError("Esta sessão já terminou.")
        self.cancel_event.set()
        with self.progress_lock:
            self.execution["stop_requested"] = True
            self._publish_execution()
        self.progress(
            job_id,
            message="Parando com segurança. Aguardando as consultas em andamento retornarem.",
        )

    def stop_source(
        self, job_id, provider, reason="Fonte pausada por você.", outcome=""
    ):
        if job_id != self.running_job or provider not in self.execution.get(
            "providers", {}
        ):
            raise ValueError("Esta fonte não está ativa nesta sessão.")
        self.enricher.provider_events[provider].set()
        with self.progress_lock:
            self.execution["providers"][provider]["state"] = "paused"
            self.execution["providers"][provider]["reason"] = reason
            self.execution["providers"][provider]["outcome"] = outcome
            self.execution["providers"][provider]["retry_at"] = None
            self._publish_execution()

    def import_library(self, job_id=None, selection=None):
        with self.db.session() as session:
            selection = selection or get_setting(
                session, "sources", {"liked": True, "playlists": []}
            )
        available = (
            {item["id"]: item for item in self.spotify.available_playlists()}
            if selection.get("playlists") or selection.get("all_playlists")
            else {}
        )
        if selection.get("all_playlists"):
            selection = {**selection, "playlists": sorted(available)}
        if not selection.get("liked") and not selection.get("playlists"):
            raise ValueError("Selecione ao menos uma origem disponível.")
        with self.progress_lock:
            self.execution["selection"] = selection
            self._publish_execution()
        check_stop(self.cancel_event)
        self.progress(
            job_id,
            stage="Importando biblioteca",
            message="Lendo as origens e completando os metadados das faixas.",
        )
        snapshot, completed, skipped = [], [], []
        requested = (["liked"] if selection.get("liked") else []) + selection.get(
            "playlists", []
        )
        for source_id in requested:
            check_stop(self.cancel_event)
            name = (
                "Músicas curtidas"
                if source_id == "liked"
                else available.get(source_id, {}).get("name", "Playlist indisponível")
            )
            self.progress(job_id, message="Importando " + name)
            try:
                if source_id == "liked":
                    entries = self.spotify.saved_tracks()
                elif source_id in available:
                    entries = self.spotify.pages(
                        f"playlists/{self.spotify.identifier(source_id)}/items?limit=50"
                    )
                else:
                    raise SpotifyHTTPError(404)
            except SpotifyHTTPError as error:
                if error.status_code not in (403, 404):
                    raise
                skipped.append(
                    {"id": source_id, "name": name, "http_status": error.status_code}
                )
                self.api_event(
                    "spotify",
                    "skipped",
                    f"Origem sem acesso ({error.status_code}). Dados anteriores preservados: {name}.",
                )
                continue
            completed.append(source_id)
            snapshot.extend(
                (source_id, name, item) for item in entries if isinstance(item, dict)
            )
        with self.progress_lock:
            self.execution["import_summary"] = {
                "requested": len(requested),
                "completed": len(completed),
                "skipped": skipped,
            }
            self._publish_execution()
        check_stop(self.cancel_event)
        self.progress(
            job_id, message="Completando dados das faixas em lotes de até 50."
        )
        with self.db.session() as session:
            cached_tracks = list(session.scalars(select(Track)))
            covers = album_images(session, [track.uri for track in cached_tracks])
            known = {
                track.uri: track
                for track in cached_tracks
                if track.title
                and track.artists
                and track.album
                and track.album_date
                and track.duration_ms
                and track.isrc
                and covers.get(track.uri)
            }
        details = self.spotify.complete_tracks(
            [entry.get("item") or entry.get("track") or {} for _, _, entry in snapshot],
            known=known,
        )
        prepared = []
        for source_id, name, entry in snapshot:
            item = entry.get("item") or entry.get("track") or {}
            uri = item.get("uri") if isinstance(item, dict) else None
            prepared.append(
                (source_id, name, {**entry, "item": item, "_details": details.get(uri)})
            )
        check_stop(self.cancel_event)
        commit_snapshot(self.db, prepared, completed, "liked" in completed)
        # A análise inclui apenas origens lidas nesta sessão; falhas não apagam vínculos antigos.
        with self.progress_lock:
            self.execution["selection"] = {
                "liked": "liked" in completed,
                "playlists": [key for key in completed if key != "liked"],
            }
            self._publish_execution()
        with self.db.session() as session:
            set_setting(
                session, "analysis_wizard_selection", dict(self.execution["selection"])
            )
            set_setting(session, "sources", selection)
            if available:
                set_setting(
                    session,
                    "available_playlists",
                    {
                        "items": [
                            {
                                "id": item["id"],
                                "name": item.get("name", "Playlist"),
                                "image": spotify_image(item.get("images")),
                                "total": (
                                    item.get("items") or item.get("tracks") or {}
                                ).get("total"),
                            }
                            for item in available.values()
                        ]
                    },
                )

    def enrich_and_classify(
        self, job_id=None, force=False, selection=None, providers=None
    ):
        Analyzer(self, job_id, force, selection, providers).run()

    def fallback_title_after_error(self, job_id, uri):
        if (
            self.execution.get("title_fallback")
            and not self.execution.get("defer_title_fallback")
            and not self.cancel_event.is_set()
        ):
            from app.title_language import apply_title_fallback

            return apply_title_fallback(
                self, job_id, selection={"uris": [uri]}, in_queue=True
            )

    def classify_one(self, uri, *, seal=False, refine_language=False):
        with self.db.session() as session:
            if refine_language:
                from app.language_decisions import apply_language

                track = session.get(Track, uri)
                evidence = list(
                    session.scalars(select(Evidence).where(Evidence.track_uri == uri))
                )
                if apply_language(session, track, evidence):
                    bump(session)
                return
            track = session.get(Track, uri)
            evidence = list(
                session.scalars(select(Evidence).where(Evidence.track_uri == uri))
            )
            genres = {item.id: item for item in session.scalars(select(Genre))}
            changed = classify_track(session, track, evidence, genres, seal=seal)
            if changed:
                bump(session)

    def record_source_result(self, uri, provider, outcome, payload, url, **details):
        with self.db.session() as session:
            save_result(session, uri, provider, outcome, payload, url, **details)
            if (
                details.get("diagnostic")
                or outcome == "stopped"
                or self.execution.get("defer_source_decisions")
            ):
                return
            from app.language_tasks import language_task

            if language_task(self.execution):
                return
            session.flush()
            track = session.get(Track, uri)
            evidence = list(
                session.scalars(select(Evidence).where(Evidence.track_uri == uri))
            )
            if self.execution.get("collect_only"):
                if self._apply_collected_metadata(session, track, evidence):
                    bump(session)
                return
            genres = {item.id: item for item in session.scalars(select(Genre))}
            if classify_track(session, track, evidence, genres):
                bump(session)

    @staticmethod
    def _apply_collected_metadata(session, track, evidence):
        from app.classification_inputs import recording_date
        from app.language_decisions import apply_language

        before = (track.language, track.recording_date)
        track.recording_date = recording_date(
            evidence, track, datetime.now(timezone.utc)
        )
        apply_language(session, track, evidence, strict=True)
        return before != (track.language, track.recording_date)

    def collect_saved_metadata(self, selection=None):
        """Reaproveita idiomas e datas; os gêneros aguardam a etapa de classificação."""
        with self.db.session() as session:
            tracks = list(session.scalars(selected_tracks(select(Track), selection)))
            sources = defaultdict(list)
            for item in session.scalars(
                select(Evidence).where(Evidence.track_uri.in_([t.uri for t in tracks]))
            ):
                sources[item.track_uri].append(item)
            changed = sum(
                self._apply_collected_metadata(session, track, sources[track.uri])
                for track in tracks
            )
            if changed:
                bump(session)

    def classify_cached(self, selection=None, *, seal=False, refresh=False):
        from app.recording_reuse import reuse_verified_languages

        with self.reviewing(), self.db.session() as session:
            query = selected_tracks(select(Track), selection)
            reused = reuse_verified_languages(session, query) if seal else 0
            session.flush()
            summary = classify_saved(
                session,
                query,
                seal=seal,
                refresh=refresh,
            )
            if seal:
                summary["reused_recordings"] = reused
            if summary["changed"] or reused:
                bump(session)
            if seal:
                set_setting(
                    session, "cataloguing_last_run", {**summary, "at": utcnow()}
                )
            return summary

    def resolve_language_data(self):
        """Usa somente metadados locais; não agenda consultas ou áudio."""
        from app.recording_reuse import reuse_verified_languages

        with self.reviewing(), self.db.session() as session:
            query = select(Track).where(
                Track.local.is_(False), ~Track.uri.startswith("spotify:local:")
            )
            tracks = list(session.scalars(query))
            before = {track.uri: track.language for track in tracks}
            reused = reuse_verified_languages(session, query)
            session.flush()
            from app.language_decisions import apply_language

            refined = 0
            for track in tracks:
                evidence = list(
                    session.scalars(
                        select(Evidence).where(Evidence.track_uri == track.uri)
                    )
                )
                changed = apply_language(session, track, evidence)
                refined += bool(changed and track.status == "automatic")
            summary = {
                "changed": sum(track.language != before[track.uri] for track in tracks),
                "evaluated": len(tracks),
            }
            summary.update(
                reused_recordings=reused,
                refined_catalogued_languages=refined,
                languages_changed=sum(
                    track.language != before[track.uri] for track in tracks
                ),
            )
            if summary["changed"] or reused or refined:
                bump(session)
            set_setting(
                session, "language_last_resolution", {**summary, "at": utcnow()}
            )
            return summary

    def provider_health(self):
        with self.db.session() as session:
            latest = []
            for provider in PROVIDERS:
                item = session.scalar(
                    select(SourceAttempt)
                    .where(SourceAttempt.provider == provider)
                    .order_by(SourceAttempt.id.desc())
                    .limit(1)
                )
                outcome = item.outcome if item else None
                if (
                    item
                    and provider == "lastfm"
                    and item.http_status in {406, 418}
                    and "scraping" in item.message.lower()
                ):
                    outcome = "request_blocked"
                latest.append(
                    {
                        "provider": provider,
                        "name": provider_labels(self.enricher.settings)[provider],
                        "attempt": item,
                        "label": (
                            OUTCOMES.get(outcome, "Não verificada")
                            if item
                            else "Não verificada"
                        ),
                    }
                )
            return latest

    def library(self):
        if not self.spotify.connected:
            return []
        with self.db.session() as session:
            available = get_setting(session, "available_playlists", {"items": []})[
                "items"
            ]
            selection = get_setting(
                session, "sources", {"liked": True, "playlists": []}
            )
            remote = {item["id"]: item for item in available}
            remote["liked"] = {
                "id": "liked",
                "name": "Músicas curtidas",
                "total": get_setting(session, "liked_total", {}).get("total"),
            }
            tracks = {track.uri: track for track in session.scalars(select(Track))}
            genres = {genre.id: genre for genre in session.scalars(select(Genre))}
            version = revision(session)["taxonomy"]
            origins = defaultdict(set)
            for origin in session.scalars(select(Origin)):
                origins[origin.source_id].add(origin.track_uri)
                remote.setdefault(
                    origin.source_id,
                    {
                        "id": origin.source_id,
                        "name": origin.source_name,
                        "unavailable": True,
                    },
                )
            items = []
            for key, item in remote.items():
                uris = origins[key]
                accepted = sum(
                    catalogued(tracks[uri], genres, version)
                    for uri in uris
                    if uri in tracks
                )
                items.append(
                    {
                        **item,
                        "count": len(uris),
                        "accepted": accepted,
                        "pending": len(uris) - accepted,
                        "selected": (
                            selection.get("liked", False)
                            if key == "liked"
                            else key in selection.get("playlists", [])
                        ),
                    }
                )
            return sorted(
                items, key=lambda item: (item["id"] != "liked", item["name"].casefold())
            )

    def confirm(
        self, uri, genre_id, language, date_value="", evidence_url="", token=None
    ):
        validate_date(date_value)
        with self.reviewing(), self.db.session() as session:
            track = session.get(Track, uri)
            genre = session.get(Genre, genre_id)
            if track is None or genre is None or genre.archived:
                raise ValueError("Selecione uma faixa e um gênero ativo.")
            if token is not None and token != review_token(track):
                raise ValueError(
                    "Esta faixa foi revisada em outra tela. Atualize antes de confirmar."
                )
            if genre.dominant and session.get(Genre, genre.dominant).archived:
                raise ValueError("O pai dominante precisa estar ativo.")
            if language in {"und", "pt", "mul"} and genre.id != "soundtrack":
                raise ValueError(
                    "Confirme o idioma elegível antes de aceitar a classificação."
                )
            if not eligible(genre, language):
                raise ValueError("O idioma escolhido não é elegível para esse gênero.")
            if track.status == "automatic":
                track.review_result = (
                    "correct"
                    if track.genre_id == genre_id and track.language == language
                    else "corrected"
                )
            track.genre_id, track.language, track.manual_language = (
                genre_id,
                language,
                language,
            )
            track.status, track.manual_date = "confirmed", date_value
            saved_decision = session.get(CatalogDecision, uri)
            if saved_decision is not None:
                session.delete(saved_decision)
            track.reviewed_at = utcnow()
            track.classified_at = utcnow()
            track.reason = "Decisão confirmada por você."
            if evidence_url:
                if not evidence_url.startswith("https://"):
                    raise ValueError("Use uma referência com HTTPS.")
                existing = session.scalar(
                    select(Evidence).where(
                        Evidence.track_uri == uri, Evidence.provider == "editorial"
                    )
                )
                if existing is None:
                    session.add(
                        Evidence(
                            track_uri=uri,
                            provider="editorial",
                            url=evidence_url,
                            payload={
                                "matched": True,
                                "note": "Referência editorial confirmada pelo usuário.",
                            },
                        )
                    )
                else:
                    existing.url = evidence_url
            bump(session)

    def proposal_impact(self, proposal_id):
        with self.db.session() as session:
            proposal = session.get(Proposal, proposal_id)
            if not proposal or proposal.state != "pending":
                raise ValueError("Sugestão indisponível.")
            genres = {genre.id: genre for genre in session.scalars(select(Genre))}
            original = genres[proposal.genre_id]
            replacement = {
                key: getattr(original, key)
                for key in (
                    "id",
                    "name",
                    "languages",
                    "aliases",
                    "parents",
                    "dominant",
                    "archived",
                )
            }
            replacement["aliases"] = sorted(set(original.aliases) | {proposal.alias})
            genres[proposal.genre_id] = SimpleNamespace(**replacement)
            evidence_by_track = defaultdict(list)
            for item in session.scalars(select(Evidence)):
                evidence_by_track[item.track_uri].append(item)
            changes = []
            for track in session.scalars(
                select(Track).where(Track.status != "confirmed")
            ):
                evidence = evidence_by_track[track.uri]
                if not any(
                    proposal.alias
                    in {normalize(tag) for tag in item.payload.get("tags", [])}
                    for item in evidence
                    if item.payload.get("matched") and fresh(item, track=track)
                ):
                    continue
                decision = classify(track, evidence, genres)
                changes.append(
                    {
                        "uri": track.uri,
                        "title": track.title,
                        "before": track.genre_id,
                        "after": decision.genre_id,
                        "state": decision.status,
                    }
                )
            examples = [session.get(Track, uri) for uri in proposal.examples]
            current_revision = revision(session)["number"]
            return proposal, changes, examples, current_revision

    def set_languages(self, uris, language):
        from app.domain import LANGUAGES

        if language not in LANGUAGES or language in ("und", "pt", "mul"):
            raise ValueError(
                "Escolha um idioma definido para a reclassificação em lote."
            )
        with self.reviewing(), self.db.session() as session:
            tracks = [session.get(Track, uri) for uri in set(uris)]
            if not tracks or any(track is None for track in tracks):
                raise ValueError("Selecione faixas válidas.")
            selected = [track.uri for track in tracks if track.status != "confirmed"]
            from app.language_decisions import apply_language

            for track in tracks:
                if track.uri in selected:
                    evidence = list(
                        session.scalars(
                            select(Evidence).where(Evidence.track_uri == track.uri)
                        )
                    )
                    apply_language(session, track, evidence, manual=language)
            bump(session)

    def marker(self, session, playlist):
        return f"[GenreFi:{get_setting(session, 'instance')['id']}:{playlist.id}]"

    def _remote(self, session, playlist):
        if not playlist.spotify_id:
            found = self.spotify.locate_managed(self.marker(session, playlist))
            if len(found) > 1:
                raise ValueError(
                    "Há playlists duplicadas com o identificador desta regra. Confira no Spotify antes de prosseguir."
                )
            if found:
                playlist.spotify_id = found[0]["id"]
        if playlist.spotify_id:
            return {
                "id": playlist.spotify_id,
                **self.spotify.playlist_contents(playlist.spotify_id),
            }
        return {"id": None, "snapshot": None, "uris": [], "name": ""}

    def preview_sync(self):
        self.require_idle()
        with self.db.session() as session:
            genres = {item.id: item for item in session.scalars(select(Genre))}
            tracks = list(session.scalars(select(Track)))
            sources = source_context(session.scalars(select(Origin)))
            version = revision(session)
            plans = []
            for playlist in session.scalars(
                select(Playlist).where(Playlist.enabled.is_(True))
            ):
                target = [
                    track.uri
                    for track in playlist_tracks(
                        tracks, playlist.rules, genres, version["taxonomy"], sources
                    )
                ]
                remote = self._remote(session, playlist)
                added = list((Counter(target) - Counter(remote["uris"])).elements())
                removed = list((Counter(remote["uris"]) - Counter(target)).elements())
                plans.append(
                    {
                        "playlist_id": playlist.id,
                        "name": playlist.name,
                        "target": target,
                        "remote": remote,
                        "added": added,
                        "removed": removed,
                        "order_changed": remote["uris"] != target,
                    }
                )
            if not plans:
                raise ValueError(
                    "Crie ou habilite uma playlist antes de preparar a sincronização."
                )
            preview = Preview(
                id=uuid.uuid4().hex,
                kind="sync",
                revision=version["number"],
                payload={"plans": plans},
            )
            session.add(preview)
            return preview.id

    def _load_preview(self, session, preview_id, kind, *, check_revision=True):
        preview = session.get(Preview, preview_id)
        if preview is None or preview.kind != kind or preview.state != "ready":
            raise ValueError("Prepare uma nova prévia para executar esta operação.")
        if check_revision and preview.revision != revision(session)["number"]:
            raise ValueError(
                "O catálogo ou as regras mudaram. Prepare uma nova prévia para confirmar."
            )
        if datetime.fromisoformat(preview.created_at) < datetime.now(
            timezone.utc
        ) - timedelta(minutes=30):
            raise ValueError(
                "A prévia expirou. Atualize os dados e confirme novamente."
            )
        return preview

    def execute_sync(self, preview_id, job_id=None):
        with self.db.session() as session:
            preview = self._load_preview(session, preview_id, "sync")
            plans = preview.payload["plans"]
            for plan in plans:
                playlist = session.get(Playlist, plan["playlist_id"])
                remote = self._remote(session, playlist)
                if remote != plan["remote"]:
                    raise ValueError(
                        "Uma playlist mudou no Spotify. Prepare uma nova prévia para confirmar as diferenças."
                    )
            preview.state = "executing"
        self.db.backup()
        self.progress(
            job_id, stage="Sincronizando playlists", processed=0, total=len(plans)
        )
        for index, plan in enumerate(plans):
            check_stop(self.cancel_event)
            with self.db.session() as session:
                playlist = session.get(Playlist, plan["playlist_id"])
                playlist.state = "syncing"
                marker = self.marker(session, playlist)
                spotify_id = playlist.spotify_id
            try:
                if spotify_id and plan["remote"]["id"]:
                    current = {
                        "id": spotify_id,
                        **self.spotify.playlist_contents(spotify_id),
                    }
                    if current != plan["remote"]:
                        raise ValueError(
                            "Uma playlist mudou durante a sessão. Prepare uma nova prévia antes de gravar."
                        )
                if not spotify_id:
                    spotify_id = self.spotify.create_playlist(plan["name"], marker)
                    with self.db.session() as session:
                        session.get(Playlist, plan["playlist_id"]).spotify_id = (
                            spotify_id
                        )
                if (
                    plan["order_changed"]
                    or plan["remote"]["id"] is None
                    or plan["remote"]["name"] != plan["name"]
                ):
                    self.spotify.replace_playlist(
                        spotify_id, plan["target"], plan["name"]
                    )
                verified = self.spotify.playlist_contents(spotify_id)
                if (
                    verified["uris"] != plan["target"]
                    or verified["name"] != plan["name"]
                ):
                    raise ValueError(
                        "A verificação encontrou diferenças no Spotify. Prepare uma nova prévia para retomar."
                    )
                with self.db.session() as session:
                    playlist = session.get(Playlist, plan["playlist_id"])
                    playlist.state, playlist.synced_at = "synced", utcnow()
                    playlist.synced_revision = revision(session)["number"]
            except Exception:
                with self.db.session() as session:
                    session.get(Playlist, plan["playlist_id"]).state = "interrupted"
                    session.get(Preview, preview_id).state = "interrupted"
                raise
            self.progress(job_id, processed=index + 1)
        with self.db.session() as session:
            session.get(Preview, preview_id).state = "done"

    def _coverage(self, session):
        covered = set()
        for playlist in session.scalars(
            select(Playlist).where(
                Playlist.enabled.is_(True), Playlist.spotify_id.is_not(None)
            )
        ):
            covered.update(self.spotify.playlist_contents(playlist.spotify_id)["uris"])
        return covered

    @staticmethod
    def _liked_snapshot(items):
        result = {}
        for entry in items:
            item = entry.get("track") or entry.get("item") or {}
            if item.get("uri", "").startswith("spotify:track:"):
                result[item["uri"]] = entry.get("added_at", "")
        return result

    @staticmethod
    def _protected(likes):
        return set(sorted(likes, key=lambda uri: (likes[uri], uri), reverse=True)[:50])

    def preview_cleanup(self):
        self.require_idle()
        likes = self._liked_snapshot(self.spotify.saved_tracks())
        protected = self._protected(likes)
        with self.db.session() as session:
            covered = self._coverage(session)
            genres = {item.id: item for item in session.scalars(select(Genre))}
            taxonomy_version = revision(session)["taxonomy"]
            removable, blocked = [], []
            for uri in sorted(set(likes) - protected):
                track = session.get(Track, uri)
                if (
                    track
                    and publicable(track, genres, taxonomy_version)
                    and uri in covered
                ):
                    removable.append(uri)
                else:
                    blocked.append(uri)
            preview = Preview(
                id=uuid.uuid4().hex,
                kind="cleanup",
                revision=revision(session)["number"],
                payload={
                    "likes": likes,
                    "protected": sorted(protected),
                    "removable": removable,
                    "blocked": blocked,
                },
            )
            session.add(preview)
            return preview.id

    def execute_cleanup(self, preview_id, job_id=None):
        with self.db.session() as session:
            preview = self._load_preview(session, preview_id, "cleanup")
            plan = preview.payload
            live = self._liked_snapshot(self.spotify.saved_tracks())
            if live != plan["likes"]:
                raise ValueError(
                    "As curtidas mudaram. Prepare uma nova prévia antes de limpar."
                )
            genres = {item.id: item for item in session.scalars(select(Genre))}
            covered = self._coverage(session)
            for uri in plan["removable"]:
                track = session.get(Track, uri)
                if (
                    not track
                    or not publicable(track, genres, revision(session)["taxonomy"])
                    or uri not in covered
                ):
                    raise ValueError(
                        "Uma música perdeu a cobertura ou a classificação. Atualize a prévia."
                    )
            preview.state = "executing"
        self.db.backup()
        removable = plan["removable"]
        self.progress(
            job_id, stage="Limpando curtidas", processed=0, total=len(removable)
        )
        for offset in range(0, len(removable), 40):
            check_stop(self.cancel_event)
            # Cada lote conserva a seleção aprovada e protege as curtidas atuais mais recentes.
            live = self._liked_snapshot(self.spotify.saved_tracks())
            protected = self._protected(live)
            with self.db.session() as session:
                covered = self._coverage(session)
                genres = {item.id: item for item in session.scalars(select(Genre))}
                batch = [
                    uri
                    for uri in removable[offset : offset + 40]
                    if uri in live
                    and uri not in protected
                    and uri in covered
                    and session.get(Track, uri)
                    and publicable(
                        session.get(Track, uri), genres, revision(session)["taxonomy"]
                    )
                ]
            if batch:
                self.spotify.remove_likes(batch)
                remaining = self._liked_snapshot(self.spotify.saved_tracks())
                if any(uri in remaining for uri in batch):
                    raise ValueError(
                        "O Spotify ainda mostra curtidas retiradas. Atualize a prévia para retomar."
                    )
                with self.db.session() as session:
                    for uri in batch:
                        session.get(Track, uri).liked_at = None
                    session.execute(
                        delete(Origin).where(
                            Origin.source_id == "liked", Origin.track_uri.in_(batch)
                        )
                    )
            self.progress(job_id, processed=min(offset + 40, len(removable)))
        with self.db.session() as session:
            session.get(Preview, preview_id).state = "done"
            # O registro de execução é transitório; o catálogo permanece salvo.
            session.get(Preview, preview_id).payload = {
                "removed_candidates": len(removable)
            }
            bump(session)

    def dashboard(self):
        with self.progress_lock:
            live_job = self.running_job
            live_execution = deepcopy(self.execution) if live_job else None
        busy_at_start = self.work_lock.locked()
        with self.db.session() as session:
            tracks = list(session.scalars(select(Track)))
            coverage, enriched, tag_coverage = service_coverage(session, tracks)
            genres = {item.id: item for item in session.scalars(select(Genre))}
            version = revision(session)["taxonomy"]
            counts = {key: {"accepted": 0, "suggested": 0, "new": 0} for key in genres}
            last_job = session.scalar(select(Job).order_by(Job.created_at.desc()))
            analysis_job = session.scalar(
                select(Job)
                .where(Job.kind.in_(["import", "classify"]))
                .order_by(Job.created_at.desc())
            )
            accepted = automatic = confirmed = 0
            for track in tracks:
                valid = catalogued(track, genres, version)
                if valid:
                    accepted += 1
                    automatic += track.status == "automatic"
                    confirmed += track.status == "confirmed"
                    for key in memberships(track.genre_id, genres):
                        counts[key]["accepted"] += 1
                        if (
                            analysis_job
                            and track.classified_at
                            and track.classified_at >= analysis_job.created_at
                        ):
                            counts[key]["new"] += 1
                else:
                    for key in set(track.suggestions):
                        if key in counts:
                            counts[key]["suggested"] += 1
            audited = Counter(
                track.review_result for track in tracks if track.review_result
            )
            evidence_errors = [
                item for item in latest_attempts(session) if item.outcome in FAILURES
            ]
            playlists = list(session.scalars(select(Playlist)))
            account = get_setting(session, "account", {})
            connected = self.spotify.connected
            available = get_setting(session, "available_playlists")
            execution = (
                live_execution
                if last_job and last_job.id == live_job
                else (
                    deepcopy(get_setting(session, "job:" + last_job.id, {}))
                    if last_job
                    else {}
                )
            )
            if not last_job or last_job.state != "running":
                execution["active"] = {}
            if "uris" in (execution.get("selection") or {}):
                execution["selection"] = {
                    "track_count": len(execution["selection"]["uris"])
                }
            return {
                "total": len(tracks),
                **library_totals(
                    tracks,
                    list(session.scalars(select(Origin))),
                    get_setting(session, "origin_stats", {}),
                ),
                "connected": connected,
                "account": account if connected else {},
                "spotify_liked": (
                    get_setting(session, "liked_total", {}).get("total")
                    if connected
                    else 0
                ),
                "spotify_playlists": (
                    get_setting(session, "playlist_total", {}).get("total")
                    if connected
                    else 0
                ),
                "library_preview": (
                    library_preview(
                        (available or {}).get("items", []),
                        get_setting(session, "liked_total", {}).get("total"),
                    )
                    if connected
                    else []
                ),
                "generated_genre_playlists": len(generated_genre_playlists(playlists)),
                "available_playlists": (
                    (len(available["items"]) if available is not None else None)
                    if connected
                    else 0
                ),
                "accepted": accepted,
                "automatic": automatic,
                "confirmed": confirmed,
                "pending": len(tracks) - accepted,
                "counts": counts,
                "genres": list(genres.values()),
                "reviewed_correct": audited["correct"],
                "reviewed_corrected": audited["corrected"],
                "failures": len({item.track_uri for item in evidence_errors}),
                "job": last_job,
                "execution": execution,
                "playlists": playlists,
                "dashboard_analysis": {
                    "enriched": len(enriched),
                    "without_tags": sum(
                        is_spotify_track(t) and t.uri not in enriched for t in tracks
                    ),
                    "tags": {key: len(uris) for key, uris in tag_coverage.items()},
                    "services": [
                        {"id": key, "name": name, "count": len(coverage[key])}
                        for key, (name, _) in DASHBOARD_SERVICES.items()
                    ],
                    "personal_languages": len(personal_language_ids(session, tracks)),
                    "direct_lastfm": len(direct_lastfm_ids(session, tracks)),
                    "instrumental": sum(
                        is_spotify_track(t) and t.language == "zxx" for t in tracks
                    ),
                    "dated": sum(is_spotify_track(t) and has_date(t) for t in tracks),
                },
                "genre_indicators": [
                    {
                        "id": g.id,
                        "name": g.name,
                        "subgenre": bool(g.parents),
                        "count": counts[g.id]["accepted"],
                    }
                    for g in sorted(
                        genres.values(),
                        key=lambda g: (bool(g.parents), g.name.casefold()),
                    )
                    if not g.archived
                ],
                "insights": dashboard_insights(
                    tracks, genres, counts, playlists, version, analysis_job
                ),
                "busy": busy_at_start or self.work_lock.locked(),
                "review_available": self.review_available,
            }
