"""Fila finita de pesquisa LLM; só evidências verificadas alteram idiomas."""

import time

from sqlalchemy import select

from app.db import get_setting
from app.evidence import SourceError, fresh
from app.jobs import OperationStopped, SourceStopped, check_stop
from app.language_decisions import apply_language, language_summary, unresolved_query
from app.language_llm_client import LLM_VERSION
from app.language_research import TrackLanguageResearch
from app.language_llm_sources import VERIFIER_VERSION
from app.language_workflow import LanguageWorkflow, protected_digest
from app.models import Evidence, Track, utcnow

LLM_PROVIDER = "codex_language"


def llm_pending(session):
    sources = {
        s.track_uri: s
        for s in session.scalars(
            select(Evidence).where(Evidence.provider == LLM_PROVIDER)
        )
    }
    return [
        t
        for t in session.scalars(unresolved_query().order_by(Track.title, Track.uri))
        if not (
            (s := sources.get(t.uri))
            and fresh(s, track=t)
            and s.payload.get("llm_version") == LLM_VERSION
            and s.payload.get("verifier_version") == VERIFIER_VERSION
        )
    ]


class LLMLanguageWorkflow(LanguageWorkflow):
    def run(self):
        service = self.service
        provider = LLM_PROVIDER
        with self.db.session() as session:
            before, protected = language_summary(session), protected_digest(session)
            tracks = llm_pending(session)
            if self.selection is not None:
                allowed = set(self.selection.get("uris", []))
                tracks = [t for t in tracks if t.uri in allowed]
            initial = {t.uri: t.language for t in tracks}
            options = get_setting(session, "language_llm_options", {})
        researcher = TrackLanguageResearch(service, options)
        service.source_totals(len(tracks), providers=(provider,))
        service.progress(
            self.job_id,
            total=len(tracks),
            processed=0,
            stage="Pesquisando idiomas com Codex e conferindo fontes",
        )
        self.report(before, protected, initial, 0, finished=False)
        finished = False
        try:
            for index, track in enumerate(tracks):
                check_stop(service.cancel_event)
                if service.enricher.provider_events[provider].is_set():
                    raise SourceStopped()
                # Uma falha já registrada pode ser resolvida localmente na retomada,
                # sem repetir a requisição que falhou na passagem anterior.
                service.fallback_title_after_error(self.job_id, track.uri)
                with self.db.session() as session:
                    resolved = session.get(Track, track.uri).language not in {
                        "und",
                        "mul",
                    }
                if resolved:
                    service.source_result(provider, "skipped")
                    service.progress(
                        self.job_id, processed=index + 1, failures=len(self.failed)
                    )
                    continue
                key = f"{provider}:{track.uri}"
                report = lambda state, message: service.query_event(
                    key, track, provider, state, message
                )
                service.live_task(
                    key,
                    {
                        "uri": track.uri,
                        "title": track.title,
                        "artists": track.artist_names,
                        "provider": provider,
                    },
                )
                started_at, started, metadata = utcnow(), time.monotonic(), {}
                try:
                    payload, url, metadata = researcher.run(track, report)
                    self.save(
                        track,
                        provider,
                        payload,
                        url,
                        metadata,
                        started_at=started_at,
                        elapsed=time.monotonic() - started,
                    )
                    with self.db.session() as session:
                        current = session.get(Track, track.uri)
                        evidence = list(
                            session.scalars(
                                select(Evidence).where(Evidence.track_uri == track.uri)
                            )
                        )
                        apply_language(session, current, evidence, strict=True)
                    service.source_result(provider, "done")
                    report("done", payload["reason"])
                except SourceError as error:
                    metadata = researcher.metadata
                    self.failed.add(track.uri)
                    self.save(
                        track,
                        provider,
                        {},
                        "https://chatgpt.com/codex",
                        metadata,
                        error,
                        started_at=started_at,
                        elapsed=time.monotonic() - started,
                    )
                    service.source_result(provider, "error")
                    report("error", str(error))
                    service.fallback_title_after_error(self.job_id, track.uri)
                    if error.outcome in {
                        "rate_limit",
                        "authorization",
                        "configuration",
                    }:
                        service.stop_source(
                            self.job_id, provider, str(error), error.outcome
                        )
                        raise SourceStopped() from error
                except (OperationStopped, SourceStopped):
                    metadata = researcher.metadata
                    self.save(
                        track,
                        provider,
                        {},
                        "https://chatgpt.com/codex",
                        metadata,
                        SourceError(
                            "stopped",
                            "Pesquisa interrompida; etapas concluídas foram preservadas para retomada.",
                        ),
                        started_at=started_at,
                        elapsed=time.monotonic() - started,
                        diagnostic=True,
                    )
                    raise
                finally:
                    service.source_trace(provider, metadata)
                    service.live_task(key, None)
                service.progress(
                    self.job_id, processed=index + 1, failures=len(self.failed)
                )
            finished = True
        except SourceStopped:
            raise OperationStopped() from None
        finally:
            self.report(before, protected, initial, 0, finished=finished)
