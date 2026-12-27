"""Busca direta de letra original; títulos e artistas só identificam a página."""

import re
import time

from sqlalchemy import select, func

from app.evidence import SourceError, fresh
from app.jobs import OperationStopped, SourceStopped, check_stop
from app.language_decisions import apply_language, language_summary, unresolved_query
from app.language_llm_sources import (
    LanguageSourceVerifier,
    VERIFIER_VERSION,
    allowed_url,
)
from app.language_workflow import LanguageWorkflow, protected_digest
from app.models import Evidence, SourceAttempt, Track, utcnow
from app.taxonomy import normalize
from app.lyric_identity import song_title, PERSONAL_MATCH
from app.language_detection import LANGUAGE_ANALYSIS_VERSION

WEB_PROVIDER = "vagalume_language"
WEB_LOOKUP_VERSION = "vagalume-language-2"


def candidate_url(track):
    names = [a.get("name", "") for a in track.artists if a.get("name")]
    slug = lambda value: re.sub(
        r"[^a-z0-9]+", "-", normalize(value).replace("'", "").replace("’", "")
    ).strip("-")
    artist, title = slug(names[0]) if names else "", slug(song_title(track.title))
    if not artist or not title:
        return ""
    url = f"https://www.vagalume.com.br/{artist}/{title}.html"
    return url if allowed_url(url) else ""


def web_pending(session):
    sources = {
        s.track_uri: s
        for s in session.scalars(
            select(Evidence).where(Evidence.provider == WEB_PROVIDER)
        )
    }
    latest = (
        select(func.max(SourceAttempt.id))
        .where(SourceAttempt.provider == WEB_PROVIDER)
        .group_by(SourceAttempt.track_uri)
    )
    statuses = dict(
        session.execute(
            select(SourceAttempt.track_uri, SourceAttempt.http_status).where(
                SourceAttempt.id.in_(latest)
            )
        ).all()
    )

    def completed(track):
        source = sources.get(track.uri)
        if not source or not fresh(source, track=track):
            return False
        data, url = source.payload, candidate_url(track)
        same_query = data.get("query_url", source.url if url else "") == url
        current = (
            data.get("web_lookup_version") == WEB_LOOKUP_VERSION
            and data.get("verifier_version") == VERIFIER_VERSION
        )
        missing_page = not data.get("matched") and statuses.get(track.uri) in {404, 410}
        verified_lyrics = (
            data.get("matched")
            and data.get("language_analysis_version") == LANGUAGE_ANALYSIS_VERSION
        )
        return same_query and (current or missing_page or verified_lyrics)

    return [t for t in session.scalars(unresolved_query()) if not completed(t)]


class WebLanguageWorkflow(LanguageWorkflow):
    def cached_proof(self, track, url):
        source = self.sources(track.uri).get("codex_language")
        if source and fresh(source, track=track):
            return next(
                (
                    p
                    for p in source.payload.get("verified_sources", [])
                    if p.get("url") == url
                    and p.get("verifier_version") == VERIFIER_VERSION
                ),
                None,
            )
        return None

    def run(self):
        service, provider = self.service, WEB_PROVIDER
        with self.db.session() as session:
            before, protected = language_summary(session), protected_digest(session)
            tracks = web_pending(session)
            if self.selection is not None:
                allowed = set(self.selection.get("uris", []))
                tracks = [t for t in tracks if t.uri in allowed]
            initial = {t.uri: t.language for t in tracks}
        verifier = LanguageSourceVerifier(
            service.enricher.provider_events[provider], relaxed=True
        )
        service.source_totals(len(tracks), providers=(provider,))
        service.progress(
            self.job_id,
            total=len(tracks),
            processed=0,
            stage="Verificando letras originais no Vagalume, sem LLM",
        )
        self.report(before, protected, initial, 0, finished=False)
        finished = False
        try:
            for index, track in enumerate(tracks):
                check_stop(service.cancel_event)
                if service.enricher.provider_events[provider].is_set():
                    raise SourceStopped()
                key, url = f"{provider}:{track.uri}", candidate_url(track)
                service.live_task(
                    key,
                    {
                        "uri": track.uri,
                        "title": track.title,
                        "artists": track.artist_names,
                        "provider": provider,
                    },
                )
                started_at, started = utcnow(), time.monotonic()
                verifier.trace = {"requests": 0, "http_responses": {}}
                try:
                    proof = self.cached_proof(track, url) if url else None
                    reused = proof is not None
                    service.query_event(
                        key,
                        track,
                        provider,
                        "cached" if reused else "query",
                        (
                            "Reaproveitando página já conferida; sem nova consulta."
                            if reused
                            else "Vagalume por scraping · conferindo título, créditos, versão e letra original."
                        ),
                    )
                    if url and not reused:
                        try:
                            proof = verifier.verify(track, url, service.cancel_event)
                        except SourceError as error:
                            # URL de localização: ausência de uma página validável
                            # não prova idioma nem inexistência da música no site.
                            if (
                                error.http_status not in {404, 410}
                                and error.outcome != "invalid_response"
                            ):
                                raise
                    payload = {
                        **(proof or {}),
                        "matched": proof is not None,
                        "scope": "recording",
                        "query_url": url,
                        "method": "public_page",
                        "source_family": "vagalume",
                        "web_lookup_version": WEB_LOOKUP_VERSION,
                        "verifier_version": VERIFIER_VERSION,
                        "reason": (
                            proof.get(
                                "reason", "Idioma declarado na fonte da gravação."
                            )
                            if proof
                            else "Endereço direto sem identidade e letra original verificáveis; idioma permanece pendente."
                        ),
                    }
                    if payload.get("matching_rule") == PERSONAL_MATCH:
                        payload["scope"] = "song"
                    self.save(
                        track,
                        provider,
                        payload,
                        (
                            proof.get("url", url)
                            if proof
                            else url or "https://www.vagalume.com.br"
                        ),
                        verifier.trace,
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
                    service.source_result(provider, "cached" if reused else "done")
                    service.query_event(key, track, provider, "done", payload["reason"])
                except SourceError as error:
                    self.failed.add(track.uri)
                    self.save(
                        track,
                        provider,
                        {},
                        url or "https://www.vagalume.com.br",
                        verifier.trace,
                        error,
                        started_at=started_at,
                        elapsed=time.monotonic() - started,
                    )
                    service.source_result(provider, "error")
                    service.query_event(key, track, provider, "error", str(error))
                    if error.outcome in {
                        "authorization",
                        "request_blocked",
                        "access_blocked",
                        "rate_limit",
                    }:
                        service.stop_source(
                            self.job_id, provider, str(error), error.outcome
                        )
                        raise SourceStopped() from error
                finally:
                    service.source_trace(provider, verifier.trace)
                    service.live_task(key, None)
                service.progress(
                    self.job_id, processed=index + 1, failures=len(self.failed)
                )
            finished = True
        except SourceStopped:
            raise OperationStopped() from None
        finally:
            self.report(before, protected, initial, 0, finished=finished)
