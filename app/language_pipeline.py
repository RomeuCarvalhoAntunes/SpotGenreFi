"""Ordem única de busca; só pendências seguem para a próxima etapa."""

from concurrent.futures import ThreadPoolExecutor, as_completed
from sqlalchemy import select
from app.jobs import OperationStopped, SourceStopped, check_stop
from app.evidence import FAILURES
from app.language_decisions import apply_language, unresolved_query, language_summary
from app.language_workflow import LanguageWorkflow, protected_digest
from app.models import Evidence, SourceAttempt, Track

STAGES = (
    ("saved", "1 · Dados salvos e gravações idênticas"),
    ("lrclib", "2 · LRCLIB · idioma pelo texto disponível"),
    ("genius", "3 · Genius · idioma explícito da música"),
    ("metadata", "4 · MusicBrainz e Wikidata · idioma declarado"),
    ("web", "5 · Fontes públicas · pesquisa e conferência"),
    ("artist", "6 · Regra pessoal · cantor principal documentado"),
    ("title", "7 · Regra pessoal opcional · texto do título"),
)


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

        return lookup_genius_languages(self.service, self.job_id, self.uris)

    def metadata_stage(self):
        from app.language_direct import DirectLanguageWorkflow

        tracks = self.remaining()
        self.preflight(tracks)
        for track in tracks:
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
        from app.analysis import Analyzer
        from app.language_web import WebLanguageWorkflow
        from app.language_llm import LLMLanguageWorkflow
        from app.lyric_review import review_pending_lyrics

        if self.service.enricher.settings.genius_access_token:
            Analyzer(
                self.service,
                self.job_id,
                selection={"uris": [t.uri for t in self.remaining()]},
                providers=["genius_web"],
            ).run()

        WebLanguageWorkflow(self.service, self.job_id, {"uris": self.uris}).run()
        if not self.remaining():
            return {"state": "done"}
        if not self.service.codex_account.status().get("connected"):
            return {
                "state": "unconfigured",
                "reason": "Pesquisa ampliada aguarda a conta ChatGPT; fontes gratuitas já foram avaliadas.",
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
                    check_stop(service.cancel_event)
                    stage.update(
                        state="paused",
                        reason="Fonte interrompida; etapas concluídas foram preservadas.",
                    )
                finally:
                    stage["after"] = len(self.remaining())
                    stage["changed"] = remaining_before - stage["after"]
                    service._publish_execution()
            finished = not any(stage["state"] == "paused" for stage in stages)
        finally:
            service.execution["language_pipeline_finalized"] = True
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
