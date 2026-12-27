"""Execução finita, retomável e exclusiva de idiomas; não escreve no Spotify."""

from collections import Counter
from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
import time

from sqlalchemy import select

from app.db import bump, set_setting
from app.evidence import SourceError, fresh, save_result
from app.jobs import OperationStopped, SourceStopped, check_stop
from app.language_decisions import (
    apply_language,
    language_summary,
    pending_work,
    LANGUAGE_WORKFLOW_VERSION,
)
from app.language_detection import LANGUAGE_ANALYSIS_VERSION
from app.language_metadata import METADATA_LANGUAGE_VERSION
from app.language_resolution import resolve_language
from app.models import Evidence, SourceAttempt, Track, utcnow
from app.providers import LRCLIB_QUERY_VERSION
from app.track_data import recording_key
from app.wikidata_languages import (
    BATCH_SIZE,
    WIKIDATA_LANGUAGE_VERSION,
    keys_hash,
    language_payload,
    lookup_keys,
)


def protected_digest(session):
    fields = (
        "uri",
        "genre_id",
        "status",
        "recording_date",
        "manual_date",
        "album_date",
        "classified_at",
        "classification_revision",
        "suggestions",
        "reason",
        "manual_language",
        "reviewed_at",
        "review_result",
    )
    rows = [
        [getattr(t, key) for key in fields]
        for t in session.scalars(select(Track).order_by(Track.uri))
    ]
    return hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()


class LanguageWorkflow:
    def __init__(self, service, job_id, selection=None):
        self.service, self.db, self.job_id = service, service.db, job_id
        self.selection = selection
        self.failed = set()
        self.prefetched = set()
        self.batch_failed = set()
        self.batch_paused = set()

    def sources(self, uri):
        with self.db.session() as session:
            return {
                x.provider: x
                for x in session.scalars(
                    select(Evidence).where(Evidence.track_uri == uri)
                )
            }

    def cached(self, track, provider, source):
        if not source or not fresh(source, track=track):
            return False
        data = source.payload
        if provider == "musicbrainz":
            return (
                not data.get("matched")
                or data.get("language_metadata_version") == METADATA_LANGUAGE_VERSION
                or (
                    data.get("language_metadata_version") == "work-language-1"
                    and not data.get("language_metadata_work_ids")
                    and not data.get("language_metadata_candidates")
                    and not data.get("language_metadata_ambiguous")
                    and not data.get("language")
                )
            )
        if provider == "lrclib":
            return (
                data.get("language_analysis_version") == LANGUAGE_ANALYSIS_VERSION
                if data.get("matched")
                else data.get("query_version") == LRCLIB_QUERY_VERSION
            )
        return False

    def reused(self, track, provider):
        self.service.source_result(provider, "cached")
        self.service.query_event(
            f"{provider}:{track.uri}",
            track,
            provider,
            "cached",
            "Consulta concluída reutilizada; sem nova requisição.",
        )

    def save(
        self,
        track,
        provider,
        payload,
        url,
        metadata=None,
        error=None,
        *,
        started_at=None,
        elapsed=0,
        diagnostic=False,
    ):
        with self.db.session() as session:
            save_result(
                session,
                track.uri,
                provider,
                (
                    error.outcome
                    if error
                    else "matched" if payload.get("matched") else "no_match"
                ),
                {**payload, "_identity": recording_key(track), "_schema": 2},
                url,
                job_id=self.job_id,
                metadata=metadata,
                error=error,
                started_at=started_at,
                elapsed=elapsed,
                diagnostic=diagnostic,
            )

    def preflight(self, tracks):
        """Evite centenas de buscas individuais quando a busca aceita OR."""
        service, enricher = self.service, self.service.enricher
        missing = [
            t
            for t in tracks
            if t.language in {"und", "mul"}
            and not (
                (source := self.sources(t.uri).get("musicbrainz"))
                and fresh(source, track=t)
            )
        ]
        consecutive_unavailable = 0
        for offset in range(0, len(missing), 10):
            check_stop(service.cancel_event)
            group = missing[offset : offset + 10]
            if len(group) < 2:
                continue
            first = group[0]
            key = f"musicbrainz:{first.uri}"
            enricher.context.metadata = {}
            enricher.context.report = lambda state, message: service.query_event(
                key, first, "musicbrainz", state, message
            )
            enricher.context.wait = lambda seconds, reason: service.source_wait(
                "musicbrainz", seconds, reason
            )
            service.live_task(
                key,
                {
                    "uri": first.uri,
                    "title": first.title,
                    "artists": first.artist_names,
                    "provider": "musicbrainz",
                },
            )
            started_at, started = utcnow(), time.monotonic()
            try:
                if enricher.provider_events["musicbrainz"].is_set():
                    raise SourceStopped()
                service.query_event(
                    key,
                    first,
                    "musicbrainz",
                    "batch",
                    f"Buscando identidades de {len(group)} músicas em uma consulta; validação individual obrigatória.",
                )
                results = enricher.musicbrainz_search_many(group)
                consecutive_unavailable = 0
                for index, track in enumerate(group):
                    payload, url = (
                        results[track.uri]
                        if results is not None
                        else ({}, "https://musicbrainz.org")
                    )
                    self.save(
                        track,
                        "musicbrainz",
                        payload,
                        url,
                        enricher.context.metadata if index == 0 else {"requests": 0},
                        diagnostic=results is None,
                        started_at=started_at,
                        elapsed=time.monotonic() - started if index == 0 else 0,
                    )
                    if results is not None and not payload.get("matched"):
                        self.prefetched.add(track.uri)
            except (SourceError, SourceStopped) as error:
                problem = (
                    error
                    if isinstance(error, SourceError)
                    else SourceError("stopped", "Fonte pausada nesta sessão.")
                )
                for index, track in enumerate(group):
                    self.failed.add(track.uri)
                    self.batch_failed.add(track.uri)
                    if isinstance(error, SourceStopped):
                        self.batch_paused.add(track.uri)
                    self.save(
                        track,
                        "musicbrainz",
                        {},
                        "https://musicbrainz.org",
                        enricher.context.metadata if index == 0 else {},
                        problem,
                        started_at=started_at,
                        elapsed=time.monotonic() - started if index == 0 else 0,
                    )
                if isinstance(error, SourceError) and error.outcome in {
                    "authorization",
                    "configuration",
                    "access_blocked",
                    "request_blocked",
                }:
                    service.stop_source(
                        self.job_id, "musicbrainz", str(error), error.outcome
                    )
                if isinstance(error, SourceError) and error.outcome == "unavailable":
                    consecutive_unavailable += 1
                    if consecutive_unavailable >= 3:
                        service.stop_source(
                            self.job_id,
                            "musicbrainz",
                            "MusicBrainz indisponível em três lotes consecutivos, após esgotar as tentativas. Resultados preservados; retome quando a fonte voltar.",
                            "unavailable",
                        )
            finally:
                service.source_trace(
                    "musicbrainz", getattr(enricher.context, "metadata", {})
                )
                enricher.context.report = enricher.context.wait = None
                service.live_task(key, None)

    def query(self, track, provider, source):
        service, enricher = self.service, self.service.enricher
        key = f"{provider}:{track.uri}"
        started_at, started = utcnow(), time.monotonic()
        service.live_task(
            key,
            {
                "uri": track.uri,
                "title": track.title,
                "artists": track.artist_names,
                "provider": provider,
            },
        )
        enricher.context.metadata = {}
        enricher.context.report = lambda state, message: service.query_event(
            key, track, provider, state, message
        )
        enricher.context.wait = lambda seconds, reason: service.source_wait(
            provider, seconds, reason
        )
        try:
            check_stop(service.cancel_event)
            if enricher.provider_events[provider].is_set():
                raise SourceStopped()
            if provider == "musicbrainz":
                cached = source.payload if source and fresh(source, track=track) else {}
                if not cached.get("recording_id"):
                    cached, _ = enricher.musicbrainz(track)
                if cached.get("matched") and cached.get("recording_id"):
                    payload, url = enricher.musicbrainz_language(track, cached)
                else:
                    payload, url = cached, "https://musicbrainz.org"
            else:
                data = source.payload if source and fresh(source, track=track) else {}
                payload, url = enricher.lrclib(track, record_id=data.get("record_id"))
            self.save(
                track,
                provider,
                payload,
                url,
                enricher.context.metadata,
                started_at=started_at,
                elapsed=time.monotonic() - started,
            )
            service.source_result(provider, "done")
            service.query_event(
                key,
                track,
                provider,
                "done",
                payload.get("reason", "Evidência recebida."),
            )
        except SourceStopped:
            self.failed.add(track.uri)
            service.source_result(provider, "paused")
        except SourceError as error:
            self.failed.add(track.uri)
            self.save(
                track,
                provider,
                {},
                "",
                enricher.context.metadata,
                error,
                started_at=started_at,
                elapsed=time.monotonic() - started,
            )
            service.source_result(provider, "error")
            service.query_event(key, track, provider, "error", str(error))
            if error.outcome in {
                "authorization",
                "configuration",
                "access_blocked",
                "request_blocked",
            }:
                service.stop_source(self.job_id, provider, str(error), error.outcome)
        except OperationStopped:
            raise
        except Exception as error:
            self.failed.add(track.uri)
            problem = SourceError(
                "invalid_response",
                f"Resposta incompatível ({type(error).__name__}); a fila continuará.",
            )
            self.save(
                track,
                provider,
                {},
                "",
                enricher.context.metadata,
                problem,
                started_at=started_at,
                elapsed=time.monotonic() - started,
            )
            service.source_result(provider, "error")
            service.query_event(key, track, provider, "error", str(problem))
        finally:
            service.source_trace(provider, getattr(enricher.context, "metadata", {}))
            enricher.context.report = enricher.context.wait = None
            service.live_task(key, None)

    def wikidata(self, tracks):
        service, enricher = self.service, self.service.enricher
        plans, all_keys = {}, set()
        for track in tracks:
            sources = self.sources(track.uri)
            result = resolve_language(track, list(sources.values()), strict=True)
            if result.language not in {"und", "mul"} and not result.conflict:
                self.reused(track, "wikidata")
                continue
            keys = lookup_keys(track, sources.get("musicbrainz"))
            old = sources.get("wikidata")
            if (
                old
                and fresh(old, track=track)
                and old.payload.get("wikidata_language_version")
                == WIKIDATA_LANGUAGE_VERSION
                and old.payload.get("wikidata_keys_hash") == keys_hash(keys)
            ):
                self.reused(track, "wikidata")
                continue
            plans[track.uri] = (track, keys)
            all_keys.update(keys)
        results, failed_keys, request_counts = {}, set(), {}
        ordered = sorted(all_keys)
        for offset in range(0, len(ordered), BATCH_SIZE):
            check_stop(service.cancel_event)
            batch = ordered[offset : offset + BATCH_SIZE]
            affected = next(t for t, keys in plans.values() if set(keys) & set(batch))
            key = f"wikidata:{affected.uri}"
            enricher.context.metadata = {}
            enricher.context.report = lambda state, message: service.query_event(
                key, affected, "wikidata", state, message
            )
            enricher.context.wait = lambda seconds, reason: service.source_wait(
                "wikidata", seconds, reason
            )
            service.live_task(
                key,
                {
                    "uri": affected.uri,
                    "title": affected.title,
                    "artists": affected.artist_names,
                    "provider": "wikidata",
                },
            )
            try:
                if enricher.provider_events["wikidata"].is_set():
                    raise SourceStopped()
                results.update(enricher.wikidata_many(batch))
                request_counts[batch[0]] = dict(enricher.context.metadata)
            except (SourceError, SourceStopped) as error:
                failed_keys.update(batch)
                problem = (
                    error
                    if isinstance(error, SourceError)
                    else SourceError("stopped", "Fonte pausada nesta sessão.")
                )
                impacted = [t for t, keys in plans.values() if set(keys) & set(batch)]
                for index, track in enumerate(impacted):
                    self.failed.add(track.uri)
                    self.save(
                        track,
                        "wikidata",
                        {},
                        "https://www.wikidata.org",
                        enricher.context.metadata if index == 0 else {},
                        problem,
                    )
                if isinstance(error, SourceError) and error.outcome in {
                    "authorization",
                    "access_blocked",
                    "configuration",
                    "request_blocked",
                }:
                    service.stop_source(
                        self.job_id, "wikidata", str(error), error.outcome
                    )
            finally:
                service.source_trace(
                    "wikidata", getattr(enricher.context, "metadata", {})
                )
                enricher.context.report = enricher.context.wait = None
                service.live_task(key, None)
        for track, keys in plans.values():
            check_stop(service.cancel_event)
            if set(keys) & failed_keys:
                service.source_result("wikidata", "error")
                continue
            data = language_payload(keys, results)
            if not keys:
                data["reason"] = (
                    "Sem identificador musical verificado para consultar o Wikidata."
                )
            metadata = {"requests": 0}
            for key in keys:
                entry = request_counts.pop(key, {})
                metadata["requests"] += entry.get("requests", 0)
            self.save(
                track,
                "wikidata",
                data,
                "https://www.wikidata.org/wiki/"
                + (
                    data["wikidata_entities"][0]
                    if data["wikidata_entities"]
                    else "Wikidata:Main_Page"
                ),
                metadata,
            )
            service.source_result("wikidata", "done")
            service.query_event(
                f"wikidata:{track.uri}", track, "wikidata", "done", data["reason"]
            )

    def run(self):
        service = self.service
        with self.db.session() as session:
            before, protected = language_summary(session), protected_digest(session)
            tracks = pending_work(
                session,
                genius_enabled=bool(service.enricher.settings.genius_access_token),
            )
            if self.selection is not None:
                allowed = set(self.selection.get("uris", []))
                tracks = [t for t in tracks if t.uri in allowed]
            initial = {t.uri: t.language for t in tracks}
            from app.recording_reuse import reuse_verified_languages

            reused = (
                reuse_verified_languages(
                    session, select(Track).where(Track.uri.in_(list(initial)))
                )
                if tracks
                else 0
            )
            session.flush()
            for track in tracks:
                items = list(
                    session.scalars(
                        select(Evidence).where(Evidence.track_uri == track.uri)
                    )
                )
                apply_language(session, track, items, strict=True)
        service.source_totals(len(tracks))
        with service.progress_lock:
            service.execution["workload"] = {
                "selected": before["total"],
                "pending": len(tracks),
                "reused": before["total"] - len(tracks),
            }
            service._publish_execution()
        service.progress(
            self.job_id, stage="Consultando idiomas", total=len(tracks), processed=0
        )
        self.report(before, protected, initial, reused, finished=False)
        finished = False
        try:
            service.progress(self.job_id, stage="Buscando identidades em lotes")
            self.preflight(tracks)
            service.progress(self.job_id, stage="Consultando idiomas")
            with ThreadPoolExecutor(
                max_workers=1, thread_name_prefix="language-mb"
            ) as mb_pool, ThreadPoolExecutor(
                max_workers=min(4, service.enricher.settings.lrclib_workers),
                thread_name_prefix="language-lrc",
            ) as lrc_pool:
                futures = []
                for track in tracks:
                    check_stop(service.cancel_event)
                    if track.language not in {"und", "mul"}:
                        for provider in ("musicbrainz", "lrclib"):
                            self.reused(track, provider)
                        continue
                    sources = self.sources(track.uri)
                    for provider, pool in (
                        ("musicbrainz", mb_pool),
                        ("lrclib", lrc_pool),
                    ):
                        source = sources.get(provider)
                        if provider == "musicbrainz" and track.uri in self.batch_failed:
                            service.source_result(
                                provider,
                                "paused" if track.uri in self.batch_paused else "error",
                            )
                        elif provider == "musicbrainz" and track.uri in self.prefetched:
                            service.source_result(provider, "done")
                        elif self.cached(track, provider, source):
                            self.reused(track, provider)
                        else:
                            futures.append(
                                pool.submit(self.query, track, provider, source)
                            )
                try:
                    for future in as_completed(futures):
                        future.result()
                        check_stop(service.cancel_event)
                finally:
                    if service.cancel_event.is_set():
                        for future in futures:
                            future.cancel()
            service.progress(self.job_id, stage="Conferindo metadados Wikidata")
            self.wikidata(tracks)
            from app.genius_language import lookup_genius_languages

            service.execution["genius_language"] = lookup_genius_languages(
                service, self.job_id, list(initial)
            )
            for index, track in enumerate(tracks):
                check_stop(service.cancel_event)
                with self.db.session() as session:
                    current = session.get(Track, track.uri)
                    evidence = list(
                        session.scalars(
                            select(Evidence).where(Evidence.track_uri == track.uri)
                        )
                    )
                    apply_language(
                        session,
                        current,
                        evidence,
                        complete=track.uri not in self.failed,
                        strict=True,
                    )
                service.progress(
                    self.job_id, processed=index + 1, failures=len(self.failed)
                )
            finished = True
        finally:
            self.report(before, protected, initial, reused, finished=finished)

    def report(self, before, protected, initial, reused, *, finished):
        with self.db.session() as session:
            after = language_summary(session)
            report = {
                "version": LANGUAGE_WORKFLOW_VERSION,
                "at": utcnow(),
                "finished": finished,
                "before": before,
                "after": after,
                "catalog_after": language_summary(session, include_local=False),
                "selected": len(initial),
                "changed": sum(
                    session.get(Track, uri).language != code
                    for uri, code in initial.items()
                ),
                "reused_recordings": reused,
                "failed_tracks": len(self.failed),
                "title_fallback": self.service.execution.get("title_fallback_report"),
                "stages": deepcopy(self.service.execution.get("language_stages", [])),
                "protected_fields_preserved": protected_digest(session) == protected,
            }
            attempts = list(
                session.scalars(
                    select(SourceAttempt).where(SourceAttempt.job_id == self.job_id)
                )
            )
            report["providers"] = {
                name: {
                    "requests": sum(
                        x.request_count for x in attempts if x.provider == name
                    ),
                    "outcomes": dict(
                        Counter(x.outcome for x in attempts if x.provider == name)
                    ),
                }
                for name in self.service.execution.get("providers", {})
            }
            from app.language_pending import pending_language_reasons

            unresolved = list(
                session.scalars(select(Track).where(Track.language.in_(["und", "mul"])))
            )
            report["pending_reasons"] = pending_language_reasons(session, unresolved)[1]
            set_setting(session, "language_workflow_report", report)
            set_setting(session, "language_report:" + self.job_id, report)
            if report["changed"]:
                bump(session)
            if not report["protected_fields_preserved"]:
                raise RuntimeError(
                    "Os campos protegidos foram alterados durante a atualização de idiomas."
                )
