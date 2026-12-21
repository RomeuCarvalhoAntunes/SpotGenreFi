"""Fila finita de pesquisa LLM; só evidências verificadas alteram idiomas."""

import time
from urllib.parse import urlsplit

from sqlalchemy import select

from app.db import get_setting
from app.domain import LANGUAGES
from app.evidence import SourceError, fresh
from app.jobs import SourceStopped, check_stop
from app.language_decisions import apply_language, language_summary, unresolved_query
from app.language_llm_client import CodexLanguageClient, LLM_VERSION
from app.language_llm_sources import (
    LanguageSourceVerifier,
    VERIFIER_VERSION,
    allowed_url,
)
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
        client, verifier = (
            CodexLanguageClient(service.codex_account),
            LanguageSourceVerifier(service.enricher.provider_events[provider]),
        )
        service.source_totals(len(tracks))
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
                    report(
                        "query",
                        "Pesquisando fontes públicas; nenhuma resposta do modelo é confirmação por si só.",
                    )
                    result, metadata = client.research(
                        track,
                        options.get("model", ""),
                        options.get("effort", ""),
                        service.cancel_event,
                        service.enricher.provider_events[provider],
                        report,
                    )
                    verified, incomplete, source_errors = [], False, []
                    verifier.trace = {"requests": 0, "http_responses": {}}
                    for url in dict.fromkeys(result["sources"]):
                        check_stop(service.cancel_event)
                        if not allowed_url(url):
                            report(
                                "unverified",
                                "Endereço sugerido fora das fontes permitidas; ignorado sem abrir.",
                            )
                            continue
                        if service.enricher.provider_events[provider].is_set():
                            raise SourceStopped()
                        report(
                            "verifying",
                            "Conferindo a identidade da faixa e o idioma na fonte original · "
                            + (urlsplit(url).hostname or "endereço informado"),
                        )
                        try:
                            proof = verifier.verify(track, url, service.cancel_event)
                            if proof:
                                verified.append(proof)
                        except SourceError as error:
                            incomplete = True
                            source_errors.append(
                                {
                                    "host": urlsplit(url).hostname,
                                    "outcome": error.outcome,
                                }
                            )
                            report(
                                "source_error", f"{urlsplit(url).hostname} · {error}"
                            )
                    metadata["requests"] = (
                        metadata.get("requests", 0) + verifier.trace["requests"]
                    )
                    metadata["http_responses"] = verifier.trace["http_responses"]
                    codes = {
                        p["language"]
                        for p in verified
                        if p.get("language") in LANGUAGES
                        and p["language"] not in {"und", "mul"}
                    }
                    conflict = any(p.get("conflict") for p in verified)
                    conflict = conflict or (
                        bool(codes)
                        and any(p.get("language") == "mul" for p in verified)
                    )
                    candidate = (
                        result["language"] if result["language"] in LANGUAGES else "und"
                    )
                    if len(codes) > 1:
                        # Português geral e sua variante são compatíveis.
                        if codes <= {"pt", "pt-BR"}:
                            codes = {"pt-BR"}
                        else:
                            conflict = True
                    language = (
                        next(iter(codes)) if len(codes) == 1 and not conflict else "und"
                    )
                    if incomplete and not codes and not conflict:
                        raise SourceError(
                            "unavailable",
                            "Uma fonte sugerida não pôde ser conferida. A faixa permanece pendente para retomada.",
                        )
                    payload = {
                        "matched": language not in {"und", "mul"} or conflict,
                        "scope": "recording",
                        "language": language,
                        "conflict": conflict,
                        "llm_verified": language not in {"und", "mul"},
                        "llm_evidence_checked": bool(verified),
                        "llm_candidate": candidate,
                        "llm_version": LLM_VERSION,
                        "verifier_version": VERIFIER_VERSION,
                        "llm_model": metadata.get("model", "default"),
                        "llm_effort": metadata.get("effort", ""),
                        "llm_usage": metadata.get("usage", {}),
                        "verified_sources": verified,
                        "source_errors": source_errors,
                        "reason": (
                            "Idioma sustentado por fonte conferida independentemente; pesquisa assistida por Codex."
                            if language not in {"und", "mul"}
                            else (
                                "Pesquisa concluída sem evidência suficiente para preencher o idioma."
                                if not conflict
                                else "Fontes divergentes; idioma mantido pendente."
                            )
                        ),
                    }
                    url = (
                        verified[0]["url"] if verified else "https://chatgpt.com/codex"
                    )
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
                    if error.outcome in {
                        "rate_limit",
                        "authorization",
                        "configuration",
                    }:
                        service.stop_source(
                            self.job_id, provider, str(error), error.outcome
                        )
                        raise SourceStopped() from error
                finally:
                    service.source_trace(provider, metadata)
                    service.live_task(key, None)
                service.progress(
                    self.job_id, processed=index + 1, failures=len(self.failed)
                )
            finished = True
        except SourceStopped:
            from app.jobs import OperationStopped

            raise OperationStopped() from None
        finally:
            self.report(before, protected, initial, 0, finished=finished)
