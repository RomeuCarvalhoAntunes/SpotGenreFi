"""Ordem única de busca; só pendências seguem para a próxima etapa."""

from concurrent.futures import ThreadPoolExecutor, as_completed
from sqlalchemy import select
from app.jobs import OperationStopped, SourceStopped, check_stop
from app.evidence import FAILURES
from app.language_decisions import apply_language, unresolved_query, language_summary
from app.language_workflow import LanguageWorkflow, protected_digest
from app.models import Evidence, SourceAttempt, Track

from app.language_flow import STAGES
from app.evidence import fresh
from app.catalog_sources import valid_mbid


class LanguagePipeline(LanguageWorkflow):
    def remaining(self):
        with self.db.session() as session:
            return list(
                session.scalars(unresolved_query().where(Track.uri.in_(self.uris)))
            )

    def apply_saved(self):
        with self.db.session() as session:
            for track in self.remaining():
                current = session.get(type(track), track.uri)
                evidence = list(
                    session.scalars(
                        select(Evidence).where(Evidence.track_uri == track.uri)
                    )
                )
                apply_language(session, current, evidence, strict=True)

    def saved_stage(self):
        from app.recording_reuse import reuse_verified_languages
        from app.models import Track

        with self.db.session() as session:
            reused = reuse_verified_languages(
                session, select(Track).where(Track.uri.in_(self.uris))
            )
        self.apply_saved()
        return {"reused_recordings": reused}

    def lrclib_stage(self):
        tracks = self.remaining()
        with ThreadPoolExecutor(
            max_workers=min(4, self.service.enricher.settings.lrclib_workers)
        ) as pool:
            futures = []
            for track in tracks:
                check_stop(self.service.cancel_event)
                source = self.sources(track.uri).get("lrclib")
                if self.cached(track, "lrclib", source):
                    self.reused(track, "lrclib")
                else:
                    futures.append(pool.submit(self.query, track, "lrclib", source))
            for future in as_completed(futures):
                future.result()
        self.apply_saved()

    def genius_stage(self):
        from app.genius_language import lookup_genius_languages

        from app.analysis import Analyzer

        if not self.service.enricher.settings.genius_access_token:
            return {
                "state": "unconfigured",
                "reason": "Token Genius não configurado; próximas fontes continuam.",
            }
        result = lookup_genius_languages(self.service, self.job_id, self.uris)
        from app.genius_language import completed as api_completed

        remaining = self.remaining()
        with self.db.session() as session:
            saved = {
                e.track_uri: e
                for e in session.scalars(
                    select(Evidence).where(
                        Evidence.provider == "genius_language",
                        Evidence.track_uri.in_([t.uri for t in remaining]),
                    )
                )
            }
        # Falhas da API não voltam a disparar a mesma busca dentro do scraping.
        web_uris = [
            t.uri
            for t in remaining
            if api_completed(t, saved.get(t.uri))
            and saved[t.uri].payload.get("matched")
        ]
        if web_uris:
            Analyzer(
                self.service,
                self.job_id,
                selection={"uris": web_uris},
                providers=["genius_web"],
            ).run()
        paused = (
            result.get("state") == "paused"
            or self.service.enricher.provider_events["genius_web"].is_set()
        )
        return {
            "state": "paused" if paused else "done",
            "candidates": result.get("identified", 0),
            "reason": (
                "Genius pausado; dados concluídos preservados e próximas fontes continuam."
                if paused
                else f"{result.get('identified', 0)} candidatos de idioma; {len(web_uris)} músicas com página elegível para conferência. Só texto suficiente define idioma; o restante segue adiante."
            ),
        }

    def metadata_stage(self):
        from app.language_direct import DirectLanguageWorkflow

        tracks = self.remaining()
        eligible = [
            t
            for t in tracks
            if (source := self.sources(t.uri).get("musicbrainz"))
            and fresh(source, track=t)
            and valid_mbid(source.payload.get("recording_id"))
        ]
        self.service.source_totals(len(eligible), providers=("musicbrainz",))
        for track in eligible:
            check_stop(self.service.cancel_event)
            source = self.sources(track.uri).get("musicbrainz")
            if track.uri in self.batch_failed or track.uri in self.prefetched:
                continue
            if self.cached(track, "musicbrainz", source):
                self.reused(track, "musicbrainz")
            else:
                self.query(track, "musicbrainz", source)
        self.wikidata(tracks)
        self.apply_saved()
        DirectLanguageWorkflow(self.service, self.job_id, {"uris": self.uris}).run()

    def web_stage(self):
        from app.language_web import WebLanguageWorkflow

        WebLanguageWorkflow(self.service, self.job_id, {"uris": self.uris}).run()

    def research_stage(self):
        from app.language_llm import LLMLanguageWorkflow
        from app.lyric_review import review_pending_lyrics

        if not self.service.codex_account.status().get("connected"):
            return {
                "state": "unconfigured",
                "reason": "Conta ChatGPT desconectada; etapas gratuitas e resultados salvos preservados.",
            }
        review_pending_lyrics(self.service, self.job_id, self.uris)
        LLMLanguageWorkflow(self.service, self.job_id, {"uris": self.uris}).run()

    def artist_stage(self):
        from app.artist_language import apply_primary_artist_fallback

        return apply_primary_artist_fallback(self.service, self.job_id, self.uris)

    def title_stage(self):
        from app.title_language import apply_title_fallback

        if not self.service.execution.get("title_fallback"):
            return {
                "state": "disabled",
                "reason": "Inferência pelo título não foi selecionada.",
            }
        return apply_title_fallback(
            self.service, self.job_id, selection={"uris": self.uris}
        )

    def run(self):
        service = self.service
        with self.db.session() as session:
            tracks = list(session.scalars(unresolved_query()))
            if self.selection is not None:
                allowed = set(self.selection.get("uris", []))
                tracks = [track for track in tracks if track.uri in allowed]
            initial = {track.uri: track.language for track in tracks}
            before, protected = language_summary(session), protected_digest(session)
        self.uris = list(initial)
        service.execution["language_search"] = {
            "selected": len(initial),
            "pending": len(initial),
            "finished": False,
        }
        service.execution["defer_title_fallback"] = True
        stages = service.execution["language_stages"] = []
        finished = False
        service.source_totals(len(tracks))
        try:
            for key, label in STAGES:
                check_stop(service.cancel_event)
                remaining_before = len(self.remaining())
                stage = {
                    "key": key,
                    "label": label,
                    "before": remaining_before,
                    "state": "running",
                }
                stages.append(stage)
                service.progress(
                    self.job_id,
                    stage=label,
                    total=len(initial),
                    processed=len(initial) - remaining_before,
                )
                service._publish_execution()
                if not remaining_before:
                    stage.update(state="skipped", after=0, changed=0)
                    continue
                try:
                    result = getattr(self, key + "_stage")()
                    if isinstance(result, dict):
                        stage.update(result)
                    if stage["state"] == "running":
                        stage["state"] = "done"
                except (OperationStopped, SourceStopped):
                    if service.cancel_event.is_set():
                        stage["state"] = "interrupted"
                        raise
                    stage.update(
                        state="paused",
                        reason="Fonte interrompida; etapas concluídas foram preservadas.",
                    )
                finally:
                    stage["after"] = len(self.remaining())
                    stage["changed"] = remaining_before - stage["after"]
                    service.execution["language_search"]["pending"] = stage["after"]
                    service._publish_execution()
            # Uma fonte pausada não significa que a execução das demais foi interrompida.
            finished = True
        finally:
            service.execution["language_pipeline_finalized"] = True
            service.execution["language_search"].update(
                pending=len(self.remaining()), finished=finished
            )
            service._publish_execution()
            with self.db.session() as session:
                self.failed.update(
                    session.scalars(
                        select(SourceAttempt.track_uri).where(
                            SourceAttempt.job_id == self.job_id,
                            SourceAttempt.outcome.in_(FAILURES),
                        )
                    )
                )
            self.report(before, protected, initial, 0, finished=finished)
