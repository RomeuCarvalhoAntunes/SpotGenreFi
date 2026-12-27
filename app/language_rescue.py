"""Passagem finita de revisão de letras, títulos e fontes alternativas."""

from collections import Counter
from copy import deepcopy
from sqlalchemy import select
from app.db import get_setting, set_setting
from app.evidence import SourceError, save_result
from app.jobs import check_stop, OperationStopped
from app.language_decisions import apply_language, language_summary, unresolved_query
from app.language_llm_client import CodexLanguageClient
from app.language_llm_sources import LanguageSourceVerifier
from app.language_workflow import LanguageWorkflow, protected_digest
from app.models import Evidence, Track, SourceAttempt
from app.track_data import recording_key
from app.title_language import apply_title_fallback
from app.lyric_review import review_pending_lyrics
from app.recording_language import lookup_recording_languages
from app.artist_language import apply_primary_artist_fallback
from app.genius_language import lookup_genius_languages

ALTERNATIVE_VERSION = "alternative-language-2"


def alternative_sources(service, job_id, uris):
    with service.db.session() as session:
        tracks = list(session.scalars(unresolved_query().where(Track.uri.in_(uris))))
        options = get_setting(session, "language_llm_options", {})
        excluded = {}
        states = {}
        for track in tracks:
            old = get_setting(session, "language_research:" + track.uri, {})
            excluded[track.uri] = list(
                dict.fromkeys(
                    u
                    for stage in old.get("stages", {}).values()
                    for u in stage.get("result", {}).get("sources", [])
                )
            )
            current = get_setting(session, "alternative_research:" + track.uri, {})
            states[track.uri] = (
                deepcopy(current)
                if current.get("identity") == recording_key(track)
                else {"identity": recording_key(track), "version": ALTERNATIVE_VERSION}
            )
            if states[track.uri].get("version") != ALTERNATIVE_VERSION:
                states[track.uri]["version"] = ALTERNATIVE_VERSION
                states[track.uri].pop("complete", None)
                states[track.uri].pop("checked", None)
    client = CodexLanguageClient(service.codex_account)
    stop = service.enricher.provider_events["codex_language"]
    discovery = [t for t in tracks if "urls" not in states[t.uri]]
    for offset in range(0, len(discovery), 5):
        check_stop(service.cancel_event)
        group = discovery[offset : offset + 5]
        service.progress(
            job_id, stage=f"Buscando fontes alternativas · lote de {len(group)} faixas"
        )
        try:
            found, metadata = client.research_alternatives(
                group,
                excluded,
                options.get("model", ""),
                options.get("effort", ""),
                service.cancel_event,
                stop,
                lambda state, message: None,
            )
        except SourceError as error:
            if error.outcome in {"rate_limit", "authorization", "configuration"}:
                return {
                    "selected": len(tracks),
                    "state": "paused",
                    "outcome": error.outcome,
                    "reason": str(error),
                }
            with service.db.session() as session:
                for track in group:
                    states[track.uri]["discovery_error"] = error.outcome
                    set_setting(
                        session, "alternative_research:" + track.uri, states[track.uri]
                    )
                    save_result(
                        session,
                        track.uri,
                        "alternative_language",
                        error.outcome,
                        {},
                        "",
                        job_id=job_id,
                        error=error,
                    )
            continue
        with service.db.session() as session:
            for index, track in enumerate(group):
                state = states[track.uri]
                state["urls"] = found[track.uri]
                set_setting(session, "alternative_research:" + track.uri, state)
                session.add(
                    SourceAttempt(
                        track_uri=track.uri,
                        job_id=job_id,
                        provider="alternative_language",
                        outcome="matched" if state["urls"] else "no_match",
                        request_count=metadata.get("requests", 1) if index == 0 else 0,
                        message="Descoberta em lote de fontes alternativas; idioma ainda depende de conferência.",
                    )
                )
    changed, errors = 0, 0
    verifier = LanguageSourceVerifier(stop, broad=True, relaxed=True)
    for index, track in enumerate(tracks):
        check_stop(service.cancel_event)
        state = states[track.uri]
        if "urls" not in state:
            errors += 1
            service.progress(job_id, processed=index + 1, failures=errors)
            continue
        if state.get("complete"):
            continue
        count = [0]

        def extract(current, blocks):
            if count[0] >= 1:
                return {"original": False}
            count[0] += 1
            value, usage = client.select_lyrics(
                current,
                blocks,
                options.get("model", ""),
                options.get("effort", ""),
                service.cancel_event,
                stop,
                lambda state, message: None,
            )
            return value

        verifier.extractor = extract
        proofs = []
        failed = []
        requests = 0
        checked = state.setdefault("checked", {})
        for url in state.get("urls", [])[:3]:
            verifier.trace = {"requests": 0, "http_responses": {}}
            try:
                proof = (
                    checked[url]
                    if url in checked
                    else verifier.verify(track, url, service.cancel_event)
                )
                checked[url] = proof
                if (
                    proof
                    and proof.get("language") not in {None, "und", "mul"}
                    and not proof.get("conflict")
                ):
                    proofs.append(proof)
                    break
            except SourceError as error:
                failed.append(error.outcome)
                if error.outcome in {"rate_limit", "authorization", "configuration"}:
                    break
            finally:
                requests += verifier.trace.get("requests", 0)
            if len(failed) >= 3:
                break
        with service.db.session() as session:
            payload = (
                proofs[0]
                if proofs
                else {
                    "matched": False,
                    "language": "und",
                    "reason": "Fontes alternativas conferidas sem idioma suficiente.",
                }
            )
            payload = {
                **payload,
                "matched": bool(proofs),
                "scope": payload.get("scope", "song"),
                "alternative_version": ALTERNATIVE_VERSION,
                "_identity": recording_key(track),
                "_schema": 2,
            }
            save_result(
                session,
                track.uri,
                "alternative_language",
                "matched" if proofs else "no_match",
                payload,
                proofs[0]["url"] if proofs else "",
                job_id=job_id,
                metadata={"requests": requests},
                error=(
                    SourceError(
                        "unavailable",
                        "Há fontes alternativas indisponíveis; sem atribuição de idioma.",
                    )
                    if failed and not proofs
                    else None
                ),
            )
            session.flush()
            current = session.get(Track, track.uri)
            evidence = list(
                session.scalars(select(Evidence).where(Evidence.track_uri == track.uri))
            )
            changed += apply_language(session, current, evidence, strict=True)
            state.update(
                complete=bool(proofs) or not failed,
                failures=failed,
                matched=bool(proofs),
            )
            set_setting(session, "alternative_research:" + track.uri, state)
        errors += bool(failed)
        service.progress(job_id, processed=index + 1, failures=errors)
    return {
        "selected": len(tracks),
        "changed": changed,
        "failures": errors,
        "state": "done",
    }


class LanguageRescueWorkflow(LanguageWorkflow):
    def run(self):
        service = self.service
        with self.db.session() as session:
            tracks = list(session.scalars(unresolved_query()))
            if self.selection is not None:
                tracks = [
                    t for t in tracks if t.uri in set(self.selection.get("uris", []))
                ]
            initial = {t.uri: t.language for t in tracks}
            before = language_summary(session)
            protected = protected_digest(session)
        uris = list(initial)
        service.source_totals(len(uris))
        service.progress(
            self.job_id,
            total=len(uris),
            processed=0,
            stage="Revisando idiomas pendentes",
        )
        self.report(before, protected, initial, 0, finished=False)
        finished = False
        try:
            service.execution["genius_language"] = lookup_genius_languages(
                service, self.job_id, uris
            )
            service.execution["spotify_id_language"] = lookup_recording_languages(
                service, self.job_id, uris
            )
            service.execution["lyric_review"] = review_pending_lyrics(
                service, self.job_id, uris
            )
            service.execution["alternative_research"] = alternative_sources(
                service, self.job_id, uris
            )
            if service.execution["alternative_research"].get("state") == "paused":
                raise OperationStopped()
            service.execution["primary_artist_language"] = (
                apply_primary_artist_fallback(service, self.job_id, uris)
            )
            if service.execution.get("title_fallback"):
                apply_title_fallback(service, self.job_id)
            finished = True
        finally:
            self.report(before, protected, initial, 0, finished=finished)
