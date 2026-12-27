"""Coleta exclusiva de idiomas por identificadores diretos, sem consultar MB."""

import time

from sqlalchemy import select

from app.evidence import SourceError
from app.jobs import SourceStopped, check_stop
from app.language_decisions import apply_language, language_summary
from app.language_workflow import LanguageWorkflow, protected_digest
from app.models import Evidence, Track, LanguageDecision, utcnow
from app.wikidata_direct import (
    DIRECT_PROVIDER,
    direct_keys,
    direct_payload,
    direct_pending,
)


class DirectLanguageWorkflow(LanguageWorkflow):
    def run(self):
        service, enricher = self.service, self.service.enricher
        provider = DIRECT_PROVIDER
        with self.db.session() as session:
            before = language_summary(session)
            catalog = language_summary(session, include_local=False)
            protected = protected_digest(session)
            tracks = direct_pending(session)
            if self.selection is not None:
                allowed = set(self.selection.get("uris", []))
                tracks = [t for t in tracks if t.uri in allowed]
            initial = {t.uri: t.language for t in tracks}
        service.source_totals(len(tracks), providers=(provider,))
        with service.progress_lock:
            service.execution["workload"] = {
                "selected": catalog["total"],
                "pending": len(tracks),
                "reused": catalog["total"] - len(tracks),
            }
            service._publish_execution()
        service.progress(
            self.job_id,
            total=len(tracks),
            processed=0,
            stage="Consultando idiomas por Spotify ID e ISRC",
        )
        self.report(before, protected, initial, 0, finished=False)
        results = {}
        processed = 0
        finished = False
        plans = [
            (track, direct_keys(track, self.sources(track.uri).get("musicbrainz")))
            for track in tracks
        ]
        groups, group, group_keys = [], [], set()
        for track, keys in plans:
            if group and len(group_keys | set(keys)) > 50:
                groups.append(group)
                group, group_keys = [], set()
            group.append((track, keys))
            group_keys.update(keys)
        if group:
            groups.append(group)
        try:
            # Até 50 chaves por lote, reutilizando também os IDs já verificados.
            for entries in groups:
                check_stop(service.cancel_event)
                group = [track for track, _ in entries]
                keys = {track.uri: keys for track, keys in entries}
                new_keys = sorted(
                    {
                        key
                        for values in keys.values()
                        for key in values
                        if key not in results
                    }
                )
                enricher.context.metadata = {}

                def report(state, message):
                    for track in group:
                        service.query_event(
                            f"{provider}:{track.uri}", track, provider, state, message
                        )

                enricher.context.report = report
                enricher.context.wait = lambda seconds, reason: service.source_wait(
                    provider, seconds, reason
                )
                for track in group:
                    service.live_task(
                        f"{provider}:{track.uri}",
                        {
                            "uri": track.uri,
                            "title": track.title,
                            "artists": track.artist_names,
                            "provider": provider,
                        },
                    )
                started_at, started = utcnow(), time.monotonic()
                try:
                    if enricher.provider_events[provider].is_set():
                        raise SourceStopped()
                    if new_keys:
                        report(
                            "batch",
                            f"Consultando {len(group)} faixas por {len(new_keys)} identificadores diretos, sem MusicBrainz.",
                        )
                        results.update(enricher.wikidata_many(new_keys))
                    for index, track in enumerate(group):
                        check_stop(service.cancel_event)
                        payload = direct_payload(keys[track.uri], results)
                        entities = payload["wikidata_entities"]
                        url = "https://www.wikidata.org/wiki/" + (
                            entities[0] if entities else "Wikidata:Main_Page"
                        )
                        self.save(
                            track,
                            provider,
                            payload,
                            url,
                            (
                                enricher.context.metadata
                                if index == 0
                                else {"requests": 0}
                            ),
                            started_at=started_at,
                            elapsed=time.monotonic() - started if index == 0 else 0,
                        )
                        with self.db.session() as session:
                            current = session.get(Track, track.uri)
                            evidence = list(
                                session.scalars(
                                    select(Evidence).where(
                                        Evidence.track_uri == track.uri
                                    )
                                )
                            )
                            previous = session.get(LanguageDecision, track.uri)
                            complete = (
                                True
                                if previous and previous.completed_version
                                else None
                            )
                            apply_language(
                                session,
                                current,
                                evidence,
                                strict=True,
                                complete=complete,
                            )
                        service.source_result(
                            provider, "done" if new_keys else "cached"
                        )
                        service.query_event(
                            f"{provider}:{track.uri}",
                            track,
                            provider,
                            "done",
                            payload["reason"],
                        )
                except (SourceError, SourceStopped) as error:
                    problem = (
                        error
                        if isinstance(error, SourceError)
                        else SourceError("stopped", "Fonte pausada nesta sessão.")
                    )
                    for index, track in enumerate(group):
                        self.failed.add(track.uri)
                        self.save(
                            track,
                            provider,
                            {},
                            "https://www.wikidata.org",
                            enricher.context.metadata if index == 0 else {},
                            problem,
                            started_at=started_at,
                            elapsed=time.monotonic() - started if index == 0 else 0,
                        )
                        service.source_result(
                            provider,
                            "paused" if isinstance(error, SourceStopped) else "error",
                        )
                        service.query_event(
                            f"{provider}:{track.uri}",
                            track,
                            provider,
                            "error",
                            str(problem),
                        )
                    if isinstance(error, SourceError) and error.outcome in {
                        "authorization",
                        "access_blocked",
                        "configuration",
                        "request_blocked",
                    }:
                        service.stop_source(
                            self.job_id, provider, str(error), error.outcome
                        )
                finally:
                    service.source_trace(
                        provider, getattr(enricher.context, "metadata", {})
                    )
                    enricher.context.report = enricher.context.wait = None
                    for track in group:
                        service.live_task(f"{provider}:{track.uri}", None)
                processed += len(group)
                service.progress(
                    self.job_id, processed=processed, failures=len(self.failed)
                )
            finished = True
        finally:
            self.report(before, protected, initial, 0, finished=finished)
