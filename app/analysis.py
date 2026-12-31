"""Pipeline limitado por fonte: consultas paralelas, gravação serial e parada segura."""

from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
import time

from sqlalchemy import select

from app.db import bump
from app.jobs import OperationStopped, SourceStopped, check_stop
from app.evidence import SourceError, fresh
from app.models import Evidence, Origin, Track, utcnow
from app.spotify import RateLimited
from app.track_data import recording_key
from app.providers import resolve_providers, analysis_workers
from app.analysis_queue import AnalysisQueue
from app.language_tasks import language_task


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
        service.enricher.context.api_discovery = None
        service.enricher.context.wait = lambda delay, reason: service.source_wait(
            provider, delay, reason
        )
        values = {}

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
                    metadata["http_responses"] = {}
                dependency_missing = payload.get("dependency_missing") is True
                if dependency_missing:
                    metadata = {}
                results[track.uri] = (
                    "skipped" if dependency_missing else state,
                    payload,
                    url,
                    None if dependency_missing else error,
                    {
                        "started_at": started_at,
                        "elapsed": time.monotonic() - started,
                        "metadata": metadata,
                        "related_evidence": (
                            [
                                {
                                    "provider": "genius_language",
                                    "payload": service.enricher.context.api_discovery[
                                        0
                                    ],
                                    "url": service.enricher.context.api_discovery[1],
                                }
                            ]
                            if provider == "genius_web"
                            and service.enricher.context.api_discovery is not None
                            else []
                        ),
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
            if provider == "listenbrainz":
                from app.catalog_sources import valid_mbid

                identities = {
                    track.uri: identity if valid_mbid(identity) else None
                    for track in tracks
                    for identity in [(recording_ids or {}).get(track.uri)]
                }
                missing = (
                    {
                        "matched": False,
                        "dependency_missing": True,
                        "reason": "Sem identidade de gravação verificada no MusicBrainz; tente novamente após resolver essa fonte.",
                    },
                    "https://listenbrainz.org",
                )
                values.update(
                    {
                        track.uri: missing
                        for track in tracks
                        if not identities[track.uri]
                    }
                )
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
            elif (
                provider == "musicbrainz"
                and language_task(service.execution) == "metadata"
            ):
                with self.db.session() as session:
                    saved = session.scalar(
                        select(Evidence).where(
                            Evidence.track_uri == tracks[0].uri,
                            Evidence.provider == "musicbrainz",
                        )
                    )
                    cached = (
                        {**saved.payload, "_original_fetched_at": saved.fetched_at}
                        if saved and fresh(saved, track=tracks[0])
                        else {}
                    )
                values[tracks[0].uri] = service.enricher.musicbrainz_language(
                    tracks[0], cached
                )
            elif provider == "lrclib" and self.force:
                with self.db.session() as session:
                    saved = session.scalar(
                        select(Evidence).where(
                            Evidence.track_uri == tracks[0].uri,
                            Evidence.provider == "lrclib",
                        )
                    )
                    record_id = (
                        saved.payload.get("record_id")
                        if saved and fresh(saved, track=tracks[0])
                        else None
                    )
                values[tracks[0].uri] = service.enricher.lrclib(
                    tracks[0],
                    record_id=record_id,
                    fallback_only=language_task(service.execution) == "search_missing",
                    previous_query_version=(
                        saved.payload.get("query_version", "")
                        if saved and fresh(saved, track=tracks[0])
                        else ""
                    ),
                )
            elif provider == "genius_web":
                with self.db.session() as session:
                    saved = {
                        e.provider: e
                        for e in session.scalars(
                            select(Evidence).where(
                                Evidence.track_uri == tracks[0].uri,
                                Evidence.provider.in_(
                                    ["genius_language", "genius_web"]
                                ),
                            )
                        )
                    }
                values[tracks[0].uri] = service.enricher.genius_web(tracks[0], saved)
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
                    (
                        "Evidência recebida."
                        if payload.get("matched")
                        else payload.get("reason", "Sem correspondência segura.")
                    ),
                )
            return result("done", values)
        except OperationStopped:
            return result("canceled", values)
        except SourceStopped:
            report("paused", "Fonte pausada nesta sessão.")
            return result("paused", values)
        except SourceError as error:
            self.source_error(provider, error, report)
            return result("error", values, error=error)
        except RateLimited as error:
            problem = SourceError("rate_limit", str(error))
            self.source_error(provider, problem, report)
            return result("error", values, error=problem)
        except Exception as error:
            problem = SourceError(
                "invalid_response",
                f"Resposta incompatível da fonte ({type(error).__name__}). Retome para tentar novamente.",
            )
            report("error", str(problem))
            return result("error", values, error=problem)
        finally:
            service.enricher.context.report = None
            service.enricher.context.wait = None
            for track in tracks:
                service.live_task(f"{provider}:{track.uri}", None)

    def source_error(self, provider, error, report):
        service = self.service
        message = (
            f"HTTP {error.http_status} · {error}"
            if error.http_status is not None
            else str(error)
        )
        report("error", message)
        if error.outcome in {"authorization", "access_blocked", "configuration"}:
            service.stop_source(
                self.job_id, provider, reason=str(error), outcome=error.outcome
            )
            return
        delay = error.retry_after or (60 if error.outcome == "rate_limit" else 0)
        if delay:
            service.enricher.defer_provider(provider, delay)
            service.source_wait(provider, delay, str(error))
        metadata = getattr(service.enricher.context, "metadata", {})
        failures = metadata.get("failures", 0)
        report(
            "skipped",
            f"Música pendente nesta fonte após {failures} falha(s), limite de 3. A fila seguirá para a próxima música; as outras coletas continuam.",
        )

    def run(self):
        service = self.service
        with self.db.session() as session:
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
            selected_count = len(tracks)
            tracks = [
                track
                for track in tracks
                if self.force
                or self.diagnostic
                or self.pending_sources(track, saved.get(track.uri, {}), self.providers)
            ]
        from app.queue_estimate import build_estimate
        from collections import Counter

        estimate = None
        if service.execution.get("collect_only") and not language_task(
            service.execution
        ):
            counts = Counter()
            for track in tracks:
                if not track.local and track.uri.startswith("spotify:track:"):
                    counts.update(
                        self.providers
                        if self.force or self.diagnostic
                        else self.pending_sources(
                            track, saved.get(track.uri, {}), self.providers
                        )
                    )
            with self.db.session() as session:
                estimate = build_estimate(session, service.enricher.settings, counts)
        with service.progress_lock:
            service.execution["queue_estimate"] = estimate
            service.execution["workload"] = {
                "selected": selected_count,
                "pending": len(tracks),
                "reused": selected_count - len(tracks),
            }
            service._publish_execution()
        collect_only = service.execution.get("collect_only", False)
        if not self.diagnostic and not language_task(service.execution):
            if collect_only:
                service.collect_saved_metadata(self.selection)
            else:
                service.classify_cached(self.selection)
        service.progress(
            self.job_id,
            stage=(
                "Verificando fontes"
                if self.diagnostic
                else (
                    "Buscando tags, idiomas e datas"
                    if collect_only
                    else "Consultando dados e classificando"
                )
            ),
            total=len(tracks),
            processed=0,
        )
        settings = service.enricher.settings
        if tracks and "lrclib" in self.providers:
            from app.enrichment import language_detector

            language_detector()
        workers = analysis_workers(settings)
        pools = {
            provider: ThreadPoolExecutor(
                max_workers=workers[provider], thread_name_prefix=provider
            )
            for provider in self.providers
        }
        pending, canceled = {}, set()
        service.source_totals(len(tracks), providers=self.providers)
        plan = AnalysisQueue(tracks, {name: workers[name] for name in self.providers})
        if "listenbrainz" in self.providers:
            # Identidades válidas já salvas não esperam uma busca MB lenta anterior.
            for track in tracks:
                evidence = saved.get(track.uri, {}).get("musicbrainz")
                if self.usable_cache(evidence, track):
                    plan.musicbrainz_done(track.uri, evidence.payload)
        tracks_by_uri = {track.uri: track for track in tracks}
        remaining = {track.uri: set(self.providers) for track in tracks}
        # Consultas podem terminar em qualquer ordem; decisões só são aplicadas
        # quando todas as fontes da faixa encerram, preservando determinismo.
        service.execution["defer_source_decisions"] = True
        unsettled = set()
        processed = failures = 0

        def finish(uri, provider, state):
            nonlocal processed, failures
            if state == "canceled":
                canceled.add(uri)
            if state in {"error", "paused", "canceled"}:
                unsettled.add(uri)
            failures += state == "error"
            service.source_result(provider, state)
            remaining[uri].remove(provider)
            if not remaining[uri]:
                if collect_only and uri not in canceled and not self.diagnostic:
                    service.collect_saved_metadata({"uris": [uri]})
                if not self.diagnostic and uri in unsettled and uri not in canceled:
                    service.fallback_title_after_error(self.job_id, uri)
                if uri not in canceled:
                    processed += 1
                if not self.diagnostic and not collect_only and uri not in canceled:
                    # Fixa apenas depois das fontes terminarem, independentemente da ordem.
                    service.classify_one(
                        uri,
                        seal=uri not in unsettled,
                        refine_language=bool(language_task(service.execution)),
                    )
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
                for track in plan.blocked_listenbrainz():
                    previous = saved.get(track.uri, {}).get("listenbrainz")
                    if not (previous and previous.payload.get("dependency_missing")):
                        service.record_source_result(
                            track.uri,
                            "listenbrainz",
                            "no_match",
                            {
                                "matched": False,
                                "dependency_missing": True,
                                "_identity": recording_key(track),
                                "_schema": 2,
                                "reason": "Sem identidade de gravação verificada no MusicBrainz.",
                            },
                            "https://listenbrainz.org",
                            job_id=self.job_id,
                            metadata={"requests": 0},
                        )
                    finish(track.uri, "listenbrainz", "skipped")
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
                        for related in trace.pop("related_evidence", []):
                            service.record_source_result(
                                uri,
                                related["provider"],
                                (
                                    "matched"
                                    if related["payload"].get("matched")
                                    else "no_match"
                                ),
                                {
                                    **related["payload"],
                                    "_identity": recording_key(tracks_by_uri[uri]),
                                    "_schema": 2,
                                },
                                related["url"],
                                job_id=self.job_id,
                                metadata={"requests": 0},
                                diagnostic=self.diagnostic,
                            )
                        service.source_trace(provider, trace.get("metadata", {}))
                        if provider == "musicbrainz":
                            plan.musicbrainz_done(uri, payload)
                        if state not in {"paused", "canceled"} or trace.get(
                            "metadata", {}
                        ).get("requests"):
                            outcome = (
                                "stopped"
                                if state in {"paused", "canceled"}
                                else (
                                    error.outcome
                                    if error
                                    else (
                                        "matched"
                                        if payload.get("matched")
                                        else "no_match"
                                    )
                                )
                            )
                            service.record_source_result(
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
            service.execution.pop("defer_source_decisions", None)
            with service.progress_lock:
                service._publish_execution()
            if not self.diagnostic:
                with self.db.session() as session:
                    bump(session)
        check_stop(service.cancel_event)

    @staticmethod
    def pending_sources(track, saved, providers):
        pending = []
        for provider in providers:
            if Analyzer.usable_cache(saved.get(provider), track):
                continue
            mb = saved.get("musicbrainz")
            if (
                provider == "listenbrainz"
                and Analyzer.usable_cache(mb, track)
                and not mb.payload.get("matched")
            ):
                continue
            pending.append(provider)
        return pending

    @staticmethod
    def usable_cache(evidence, track):
        if evidence is not None and getattr(evidence, "provider", "") == "genius_web":
            from app.genius_web import completed

            return completed(track, evidence)
        return (
            evidence is not None
            and fresh(evidence, track=track)
            and (
                evidence.payload.get("matched") or evidence.payload.get("_schema") == 2
            )
        )
