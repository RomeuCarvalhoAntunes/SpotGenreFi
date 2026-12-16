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

PROVIDERS = ("musicbrainz", "lastfm", "lrclib")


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
        self.providers = tuple(providers or PROVIDERS)
        self.diagnostic = diagnostic

    def query(self, provider, track):
        service = self.service
        key = f"{provider}:{track.uri}"
        started_at, started = utcnow(), time.monotonic()
        service.enricher.context.metadata = {}

        def result(state, payload=None, url="", error=None):
            return (
                state,
                payload or {},
                url,
                error,
                {
                    "started_at": started_at,
                    "elapsed": time.monotonic() - started,
                    "metadata": dict(service.enricher.context.metadata),
                },
            )

        try:
            check_stop(service.cancel_event)
            if service.enricher.provider_events[provider].is_set():
                raise SourceStopped()
            service.live_task(
                key,
                {
                    "uri": track.uri,
                    "title": track.title,
                    "artists": track.artist_names,
                    "provider": provider,
                },
            )
            service.enricher.context.report = lambda state, message: (
                service.query_event(key, track, provider, state, message)
            )
            service.query_event(key, track, provider, "start", "Consulta iniciada.")
            payload, url = getattr(service.enricher, provider)(track)
            payload = {**payload, "_identity": recording_key(track), "_schema": 2}
            service.query_event(
                key,
                track,
                provider,
                "done",
                "Evidência recebida."
                if payload.get("matched")
                else "Consulta concluída sem correspondência segura.",
            )
            return result("done", payload, url)
        except OperationStopped:
            return result("canceled")
        except SourceStopped:
            service.query_event(
                key, track, provider, "paused", "Fonte pausada nesta sessão."
            )
            return result("paused")
        except SourceError as error:
            service.query_event(key, track, provider, "error", str(error))
            if error.outcome in {
                "authorization",
                "configuration",
                "rate_limit",
                "unavailable",
            }:
                service.stop_source(self.job_id, provider, reason=str(error))
            return result("error", error=error)
        except RateLimited as error:
            problem = SourceError("rate_limit", str(error))
            service.query_event(key, track, provider, "error", str(problem))
            service.stop_source(self.job_id, provider, reason=str(problem))
            return result("error", error=problem)
        except Exception as error:
            problem = SourceError(
                "invalid_response",
                f"Resposta incompatível da fonte ({type(error).__name__}). Retome para tentar novamente.",
            )
            service.query_event(key, track, provider, "error", str(problem))
            return result("error", error=problem)
        finally:
            service.enricher.context.report = None
            service.live_task(key, None)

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
            tracks = [
                track
                for track in tracks
                if self.force
                or self.diagnostic
                or track.uri in failed
                or track.status not in ACCEPTED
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
            "lastfm": settings.lastfm_workers,
            "lrclib": settings.lrclib_workers,
        }
        pools = {
            provider: ThreadPoolExecutor(
                max_workers=workers[provider], thread_name_prefix=provider
            )
            for provider in self.providers
        }
        pending, outstanding, canceled = {}, {}, set()
        iterator = iter(tracks)
        exhausted = False
        processed = failures = 0
        try:
            while pending or not exhausted:
                if service.cancel_event.is_set():
                    exhausted = True
                    for future in pending:
                        future.cancel()
                while not exhausted and len(outstanding) < 12:
                    if service.cancel_event.is_set():
                        exhausted = True
                        break
                    track = next(iterator, None)
                    if track is None:
                        exhausted = True
                        break
                    with self.db.session() as session:
                        cached = {
                            item.provider: item
                            for item in session.scalars(
                                select(Evidence).where(Evidence.track_uri == track.uri)
                            )
                        }
                    outstanding[track.uri] = 0
                    for provider in self.providers:
                        evidence = cached.get(provider)
                        if (
                            evidence
                            and not self.force
                            and not self.diagnostic
                            and fresh(evidence, track=track)
                            and (
                                evidence.payload.get("matched")
                                or evidence.payload.get("_schema") == 2
                            )
                        ):
                            service.query_event(
                                f"{provider}:{track.uri}",
                                track,
                                provider,
                                "cached",
                                "Evidência salva reutilizada; sem nova consulta.",
                            )
                            continue
                        future = pools[provider].submit(self.query, provider, track)
                        pending[future] = (track.uri, provider)
                        outstanding[track.uri] += 1
                    if not outstanding[track.uri]:
                        if not self.diagnostic:
                            service.classify_one(track.uri)
                        del outstanding[track.uri]
                        processed += 1
                        service.progress(self.job_id, processed=processed)
                if not pending:
                    continue
                completed, _ = wait(pending, timeout=0.2, return_when=FIRST_COMPLETED)
                for future in completed:
                    uri, provider = pending.pop(future)
                    result = (
                        ("canceled", {}, "", None, {})
                        if future.cancelled()
                        else future.result()
                    )
                    state, payload, url, error, trace = result
                    if state == "canceled":
                        canceled.add(uri)
                    if state not in {"paused", "canceled"} or trace.get(
                        "metadata", {}
                    ).get("requests"):
                        outcome = (
                            "stopped"
                            if state in {"paused", "canceled"}
                            else (
                                error.outcome
                                if error
                                else "matched"
                                if payload.get("matched")
                                else "no_match"
                            )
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
                    failures += state == "error"
                    service.source_result(provider, state)
                    outstanding[uri] -= 1
                    if outstanding[uri] == 0:
                        if uri not in canceled:
                            if not self.diagnostic:
                                service.classify_one(uri)
                            processed += 1
                        del outstanding[uri]
                    service.progress(
                        self.job_id,
                        processed=processed,
                        failures=failures,
                        message=f"{processed} de {len(tracks)} músicas concluídas.",
                    )
        finally:
            for pool in pools.values():
                pool.shutdown(wait=True, cancel_futures=True)
            if not self.diagnostic:
                with self.db.session() as session:
                    bump(session)
        check_stop(service.cancel_event)
