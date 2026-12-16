"""Pipeline limitado por fonte: consultas paralelas, gravação serial e parada segura."""

from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
import time

from sqlalchemy import select

from app.db import bump, revision
from app.domain import ACCEPTED
from app.jobs import OperationStopped, SourceStopped, check_stop
from app.evidence import SourceError, FAILURES, fresh, latest_attempts, save_result
from app.models import Evidence, Origin, Track, utcnow
from app.spotify import RateLimited
from app.track_data import recording_key
from app.providers import resolve_providers
from app.analysis_queue import AnalysisQueue


def selected_tracks(query, selection):
    if selection is None:
        return query
    if "uris" in selection:
        return query.where(Track.uri.in_(selection["uris"]))
    sources = list(selection.get("playlists", [])) + (
        ["liked"] if selection.get("liked") else []
    )
    return query.where(
        Track.uri.in_(select(Origin.track_uri).where(Origin.source_id.in_(sources)))
    )


class Analyzer:
    def __init__(
        self,
        service,
        job_id,
        force=False,
        selection=None,
        providers=None,
        diagnostic=False,
    ):
        self.service, self.db, self.job_id = service, service.db, job_id
        self.force, self.selection = force, selection
        self.providers = resolve_providers(providers)
        self.diagnostic = diagnostic

    def query(self, provider, tracks, recording_ids=None):
        """O mesmo ciclo de logs, parada e falhas atende consultas simples e lotes."""
        service = self.service
        started_at, started = utcnow(), time.monotonic()
        service.enricher.context.metadata = {}
        service.enricher.context.wait = lambda delay, reason: service.source_wait(
            provider, delay, reason
        )

        def report(state, message):
            for track in tracks:
                service.query_event(
                    f"{provider}:{track.uri}", track, provider, state, message
                )

        def result(state, values=None, error=None):
            results = {}
            owner = next(
                (
                    track.uri
                    for track in tracks
                    if not (values or {})
                    .get(track.uri, ({}, ""))[0]
                    .get("dependency_missing")
                ),
                None,
            )
            for index, track in enumerate(tracks):
                payload, url = (values or {}).get(track.uri, ({}, ""))
                metadata = dict(service.enricher.context.metadata)
                # Contar a requisição compartilhada uma única vez no histórico.
                if track.uri != owner:
                    metadata["requests"] = 0
                dependency_missing = payload.get("dependency_missing") is True
                if dependency_missing:
                    metadata = {}
                results[track.uri] = (
                    "skipped" if dependency_missing else state,
                    payload,
                    url,
                    error,
                    {
                        "started_at": started_at,
                        "elapsed": time.monotonic() - started,
                        "metadata": metadata,
                    },
                )
            return results

        try:
            check_stop(service.cancel_event)
            if service.enricher.provider_events[provider].is_set():
                raise SourceStopped()
            for track in tracks:
                service.live_task(
                    f"{provider}:{track.uri}",
                    {
                        "uri": track.uri,
                        "title": track.title,
                        "artists": track.artist_names,
                        "provider": provider,
                    },
                )
            service.enricher.context.report = report
            report("start", f"Consulta iniciada · {len(tracks)} faixa(s).")
            values = {}
            if provider == "listenbrainz":
                from app.catalog_sources import valid_mbid

                identities = {
                    track.uri: identity if valid_mbid(identity) else None
                    for track in tracks
                    for identity in [(recording_ids or {}).get(track.uri)]
                }
                ids = [identity for identity in identities.values() if identity]
                batch = service.enricher.listenbrainz_many(ids) if ids else {}
                for track in tracks:
                    values[track.uri] = batch.get(
                        identities[track.uri],
                        (
                            {
                                "matched": False,
                                "dependency_missing": True,
                                "reason": "Sem identidade de gravação verificada no MusicBrainz; tente novamente após resolver essa fonte.",
                            },
                            "https://listenbrainz.org",
                        ),
                    )
            else:
                values[tracks[0].uri] = getattr(service.enricher, provider)(tracks[0])
            for track in tracks:
                payload, url = values[track.uri]
                if provider == "discogs" or payload.get("scope") == "release":
                    payload = {**payload, "_album": track.album}
                values[track.uri] = (
                    {**payload, "_identity": recording_key(track), "_schema": 2},
                    url,
                )
                service.query_event(
                    f"{provider}:{track.uri}",
                    track,
                    provider,
                    "done",
                    "Evidência recebida."
                    if payload.get("matched")
                    else payload.get("reason", "Sem correspondência segura."),
                )
            service.enricher.recovered(provider)
            return result("done", values)
        except OperationStopped:
            return result("canceled")
        except SourceStopped:
            report("paused", "Fonte pausada nesta sessão.")
            return result("paused")
        except SourceError as error:
            self.source_error(provider, error, report)
            return result("error", error=error)
        except RateLimited as error:
            problem = SourceError("rate_limit", str(error))
            report("error", str(problem))
            service.stop_source(self.job_id, provider, reason=str(problem))
            return result("error", error=problem)
        except Exception as error:
            problem = SourceError(
                "invalid_response",
                f"Resposta incompatível da fonte ({type(error).__name__}). Retome para tentar novamente.",
            )
            report("error", str(problem))
            return result("error", error=problem)
        finally:
            service.enricher.context.report = None
            service.enricher.context.wait = None
            for track in tracks:
                service.live_task(f"{provider}:{track.uri}", None)

    def source_error(self, provider, error, report):
        service = self.service
        report("error", str(error))
        if error.outcome in {
            "authorization",
            "access_blocked",
            "configuration",
            "rate_limit",
        }:
            service.stop_source(
                self.job_id, provider, reason=str(error), outcome=error.outcome
            )
        elif error.outcome == "request_blocked":
            if getattr(service.enricher.context, "metadata", {}).get(
                "blocked_cache_hit"
            ):
                return
            count, delay = service.enricher.blocked_request(provider)
            if count >= 3:
                service.stop_source(
                    self.job_id,
                    provider,
                    reason="Três navegações consecutivas foram recusadas pelo firewall. A fonte foi pausada para evitar novas requisições; nenhuma tag foi criada.",
                    outcome=error.outcome,
                )
            else:
                service.source_wait(
                    provider,
                    delay,
                    "Página recusada. Ela não será repetida; outras páginas distintas poderão ser consultadas após o intervalo.",
                )
                report(
                    "waiting",
                    f"Página bloqueada {count}/3; sem repetir a URL. Aguardando {delay}s antes de outra página distinta.",
                )
        elif error.outcome == "unavailable":
            count, delay = service.enricher.unavailable(provider, error.retry_after)
            if count >= 3:
                service.stop_source(
                    self.job_id,
                    provider,
                    reason="Fonte indisponível após três falhas consecutivas, com intervalos de recuperação. Retome mais tarde.",
                )
            else:
                service.source_wait(provider, delay, str(error))
                report(
                    "waiting",
                    f"Falha temporária {count}/3. Próxima consulta após intervalo de recuperação de {delay}s.",
                )

    def run(self):
        service = self.service
        with self.db.session() as session:
            version = revision(session)["taxonomy"]
            retry = {
                (item.track_uri, item.provider)
                for item in latest_attempts(session)
                if item.outcome in FAILURES
            }
            failed = {uri for uri, provider in retry} | set(
                session.scalars(select(Evidence.track_uri).where(Evidence.error != ""))
            )
            tracks = list(
                session.scalars(
                    selected_tracks(
                        select(Track).order_by(Track.imported_at, Track.uri),
                        self.selection,
                    )
                )
            )
            saved = {}
            for item in session.scalars(select(Evidence)):
                saved.setdefault(item.track_uri, {})[item.provider] = item
            tracks = [
                track
                for track in tracks
                if self.force
                or self.diagnostic
                or track.uri in failed
                or track.status not in ACCEPTED
                or any(
                    not self.usable_cache(saved.get(track.uri, {}).get(provider), track)
                    for provider in self.providers
                )
                or (
                    track.status == "automatic"
                    and track.classification_revision != version
                )
            ]
        service.progress(
            self.job_id,
            stage="Verificando fontes"
            if self.diagnostic
            else "Consultando dados e classificando",
            total=len(tracks),
            processed=0,
        )
        settings = service.enricher.settings
        if tracks and "lrclib" in self.providers:
            from app.enrichment import language_detector

            language_detector()
        workers = {
            "musicbrainz": 1,
            "listenbrainz": 1,
            "discogs": settings.discogs_workers,
            "lastfm": 1 if settings.lastfm_mode == "web" else settings.lastfm_workers,
            "lrclib": settings.lrclib_workers,
        }
        pools = {
            provider: ThreadPoolExecutor(
                max_workers=workers[provider], thread_name_prefix=provider
            )
            for provider in self.providers
        }
        pending, canceled = {}, set()
        service.source_totals(len(tracks))
        plan = AnalysisQueue(tracks, {name: workers[name] for name in self.providers})
        remaining = {track.uri: set(self.providers) for track in tracks}
        processed = failures = 0

        def finish(uri, provider, state):
            nonlocal processed, failures
            if state == "canceled":
                canceled.add(uri)
            failures += state == "error"
            service.source_result(provider, state)
            remaining[uri].remove(provider)
            if not remaining[uri]:
                if uri not in canceled:
                    if not self.diagnostic:
                        service.classify_one(uri)
                    processed += 1
                del remaining[uri]

        def cached(track, provider):
            evidence = saved.get(track.uri, {}).get(provider)
            if (
                not self.force
                and not self.diagnostic
                and self.usable_cache(evidence, track)
            ):
                service.query_event(
                    f"{provider}:{track.uri}",
                    track,
                    provider,
                    "cached",
                    "Evidência salva reutilizada; sem nova consulta.",
                )
                if provider == "musicbrainz":
                    plan.musicbrainz_done(track.uri, evidence.payload)
                finish(track.uri, provider, "cached")
                return True
            return False

        try:
            # Uma evidência ListenBrainz válida não precisa esperar outra consulta MB.
            for track in list(plan.deferred.values()):
                check_stop(service.cancel_event)
                if cached(track, "listenbrainz"):
                    del plan.deferred[track.uri]
            while plan.has_work(pending):
                if service.cancel_event.is_set():
                    plan.cancel()
                    for future in pending:
                        future.cancel()
                for provider in plan.queues:
                    while not service.cancel_event.is_set():
                        track = plan.next(provider, pending)
                        if track is None:
                            break
                        if cached(track, provider):
                            continue
                        if service.enricher.provider_events[provider].is_set():
                            if provider == "musicbrainz":
                                plan.musicbrainz_done(track.uri)
                            finish(track.uri, provider, "paused")
                            continue
                        future = pools[provider].submit(self.query, provider, [track])
                        pending[future] = ([track.uri], provider)
                batch = plan.listenbrainz_batch(pending)
                if batch:
                    future = pools["listenbrainz"].submit(
                        self.query, "listenbrainz", batch, dict(plan.recording_ids)
                    )
                    pending[future] = ([track.uri for track in batch], "listenbrainz")
                if pending:
                    completed, _ = wait(
                        pending, timeout=0.2, return_when=FIRST_COMPLETED
                    )
                else:
                    completed = []
                for future in completed:
                    uris, provider = pending.pop(future)
                    results = (
                        {uri: ("canceled", {}, "", None, {}) for uri in uris}
                        if future.cancelled()
                        else future.result()
                    )
                    for uri, result in results.items():
                        state, payload, url, error, trace = result
                        if provider == "musicbrainz":
                            plan.musicbrainz_done(uri, payload)
                        if state not in {"paused", "canceled"} or trace.get(
                            "metadata", {}
                        ).get("requests"):
                            outcome = (
                                "stopped"
                                if state in {"paused", "canceled"}
                                else error.outcome
                                if error
                                else "matched"
                                if payload.get("matched")
                                else "no_match"
                            )
                            with self.db.session() as session:
                                save_result(
                                    session,
                                    uri,
                                    provider,
                                    outcome,
                                    payload,
                                    url,
                                    job_id=self.job_id,
                                    error=error,
                                    diagnostic=self.diagnostic,
                                    **trace,
                                )
                        finish(uri, provider, state)
                service.progress(
                    self.job_id,
                    processed=processed,
                    failures=failures,
                    message=f"{processed} de {len(tracks)} músicas concluídas; as fontes avançam em filas independentes.",
                )
        finally:
            for pool in pools.values():
                pool.shutdown(wait=True, cancel_futures=True)
            service.enricher.close_browser()
            if not self.diagnostic:
                with self.db.session() as session:
                    bump(session)
        check_stop(service.cancel_event)

    @staticmethod
    def usable_cache(evidence, track):
        return (
            evidence is not None
            and fresh(evidence, track=track)
            and (
                evidence.payload.get("matched") or evidence.payload.get("_schema") == 2
            )
        )
