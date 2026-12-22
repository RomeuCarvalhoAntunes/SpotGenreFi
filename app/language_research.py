"""Pesquisa em duas etapas; a busca encontra páginas e o verificador decide."""

from copy import deepcopy
from urllib.parse import urlsplit, urlunsplit

from app.db import get_setting, set_setting
from app.domain import LANGUAGES
from app.evidence import SourceError, fresh
from app.jobs import check_stop
from app.language_llm_client import CodexLanguageClient, LLM_VERSION
from app.language_llm_sources import (
    LanguageSourceVerifier,
    VERIFIER_VERSION,
    allowed_url,
)
from app.lyric_identity import PERSONAL_MATCH
from app.models import Evidence, SourceAttempt
from app.track_data import recording_key
from sqlalchemy import select


def resolution(proofs):
    codes = {
        p["language"]
        for p in proofs
        if p.get("language") in LANGUAGES and p["language"] not in {"und", "mul"}
    }
    if codes <= {"pt", "pt-BR"} and "pt-BR" in codes:
        codes = {"pt-BR"}
    conflict = (
        any(p.get("conflict") for p in proofs)
        or len(codes) > 1
        or (bool(codes) and any(p.get("language") == "mul" for p in proofs))
    )
    return next(iter(codes)) if len(codes) == 1 and not conflict else "und", conflict


class ResearchCache:
    """Guarda descobertas e resultados de páginas, sem letras ou respostas brutas."""

    def __init__(self, db, track):
        self.db, self.key = db, "language_research:" + track.uri
        identity = recording_key(track)
        with db.session() as session:
            data = deepcopy(get_setting(session, self.key, {}))
        self.data = (
            data
            if data.get("identity") == identity
            and data.get("version") == LLM_VERSION
            and data.get("verifier") == VERIFIER_VERSION
            else {
                "identity": identity,
                "version": LLM_VERSION,
                "verifier": VERIFIER_VERSION,
                "stages": {},
                "checked": {},
            }
        )

    def save(self):
        with self.db.session() as session:
            set_setting(session, self.key, deepcopy(self.data))


class TrackLanguageResearch:
    def __init__(self, service, options):
        self.service, self.options = service, options
        self.client = CodexLanguageClient(service.codex_account)
        stop = service.enricher.provider_events["codex_language"]
        self.primary = LanguageSourceVerifier(stop, relaxed=True)
        self.expanded = LanguageSourceVerifier(stop, broad=True, relaxed=True)
        self.expanded.robots, self.expanded.gates = (
            self.primary.robots,
            self.primary.gates,
        )

    def run(self, track, report):
        service, cache = self.service, ResearchCache(self.service.db, track)
        self.metadata = {"requests": 0, "http_responses": {}, "usage": {}}
        metadata = self.metadata
        proofs, errors, tiers, candidate = [], [], [], "und"
        extract_count = 0
        stop = service.enricher.provider_events["codex_language"]

        def add_usage(data):
            metadata["requests"] += data.get("requests", 0)
            for key, value in data.get("usage", {}).items():
                metadata["usage"][key] = metadata["usage"].get(key, 0) + value

        def extract(current, blocks):
            nonlocal extract_count
            if extract_count >= 3:
                return None
            extract_count += 1
            report(
                "extracting",
                "Selecionando no documento os trechos da letra original; o modelo devolve somente índices.",
            )
            selection, usage = self.client.select_lyrics(
                current,
                blocks,
                self.options.get("model", ""),
                self.options.get("effort", ""),
                service.cancel_event,
                stop,
                report,
            )
            add_usage(usage)
            return selection

        self.primary.extractor = self.expanded.extractor = extract
        with service.db.session() as session:
            web = session.scalar(
                select(Evidence).where(
                    Evidence.track_uri == track.uri,
                    Evidence.provider == "vagalume_language",
                )
            )
            attempt = session.scalar(
                select(SourceAttempt)
                .where(
                    SourceAttempt.track_uri == track.uri,
                    SourceAttempt.provider == "vagalume_language",
                )
                .order_by(SourceAttempt.id.desc())
                .limit(1)
            )
            if (
                web
                and fresh(web, track=track)
                and not web.payload.get("matched")
                and attempt
                and attempt.http_status in {404, 410}
            ):
                cache.data["checked"].setdefault(web.url, None)

        # Buscas antigas nos quatro catálogos continuam aproveitadas. Só a nova
        # etapa ampliada é aberta para uma faixa que terminou sem fonte antes.
        if not cache.data["stages"].get("primary"):
            with service.db.session() as session:
                previous = session.scalar(
                    select(Evidence).where(
                        Evidence.track_uri == track.uri,
                        Evidence.provider == "codex_language",
                    )
                )
                if (
                    previous
                    and fresh(previous, track=track)
                    and previous.payload.get("llm_version") == "codex-language-1"
                ):
                    cache.data["stages"]["primary"] = {
                        "result": {
                            "language": previous.payload.get("llm_candidate", "und"),
                            "sources": [],
                        },
                        "model": previous.payload.get("llm_model", ""),
                        "legacy_proofs": previous.payload.get("verified_sources", []),
                    }
                    cache.save()

        for tier, verifier, broad in (
            ("primary", self.primary, False),
            ("expanded_web", self.expanded, True),
        ):
            check_stop(service.cancel_event)
            if stop.is_set():
                from app.jobs import SourceStopped

                raise SourceStopped()
            stage = cache.data["stages"].get(tier)
            was_cached = stage is not None
            report(
                "expanded_search" if broad else "primary_search",
                (
                    "Pesquisa web ampliada por título e artista; procurando a página original da letra."
                    if broad
                    else "Consultando primeiro os motores principais de letras."
                ),
            )
            try:
                if stage:
                    report(
                        "cached",
                        "Descoberta de fontes já concluída; consulta ao modelo reaproveitada.",
                    )
                else:
                    result, usage = self.client.research(
                        track,
                        self.options.get("model", ""),
                        self.options.get("effort", ""),
                        service.cancel_event,
                        stop,
                        report,
                        broad,
                    )
                    add_usage(usage)
                    stage = {
                        "result": result,
                        "model": usage.get("model", self.options.get("model", "")),
                    }
                    cache.data["stages"][tier] = stage
                    cache.save()
                tiers.append(
                    {
                        "tier": tier,
                        "model": stage.get("model", ""),
                        "reused": was_cached,
                    }
                )
                result = stage["result"]
                candidate = (
                    result["language"] if result["language"] in LANGUAGES else "und"
                )
                proofs.extend(stage.get("legacy_proofs", []))
                for supplied in dict.fromkeys(result["sources"]):
                    check_stop(service.cancel_event)
                    if not allowed_url(supplied, broad=broad):
                        report(
                            "unverified",
                            "Candidata sem endereço público de letra original; ignorada.",
                        )
                        continue
                    parsed = urlsplit(supplied)
                    url = urlunsplit(
                        (parsed.scheme, parsed.netloc, parsed.path, parsed.query, "")
                    )
                    if url in cache.data["checked"]:
                        proof = cache.data["checked"][url]
                        report(
                            "cached",
                            "Página já conferida nesta estratégia; sem nova requisição.",
                        )
                    else:
                        verifier.trace = {"requests": 0, "http_responses": {}}
                        report(
                            "verifying",
                            "Conferindo título, artista principal e letra original · "
                            + (parsed.hostname or "fonte pública"),
                        )
                        try:
                            proof = verifier.verify(track, url, service.cancel_event)
                            cache.data["checked"][url] = proof
                            cache.save()
                        except SourceError as error:
                            if error.http_status in {404, 410}:
                                cache.data["checked"][url] = None
                                cache.save()
                                report(
                                    "no_match",
                                    "Página inexistente; resultado salvo sem definir idioma.",
                                )
                                continue
                            if error.outcome in {
                                "rate_limit",
                                "authorization",
                                "configuration",
                            }:
                                raise
                            errors.append(
                                {"host": parsed.hostname, "outcome": error.outcome}
                            )
                            metadata["failures"] = len(errors)
                            report("source_error", f"{parsed.hostname} · {error}")
                            if len(errors) >= 3:
                                raise SourceError(
                                    "unavailable",
                                    "Três falhas nesta faixa; seguindo para a próxima sem definir idioma.",
                                )
                            continue
                        finally:
                            metadata["requests"] += verifier.trace.get("requests", 0)
                            for code, count in verifier.trace.get(
                                "http_responses", {}
                            ).items():
                                metadata["http_responses"][code] = (
                                    metadata["http_responses"].get(code, 0) + count
                                )
                    if proof and proof not in proofs:
                        proofs.append(proof)
                    language, conflict = resolution(proofs)
                    if conflict:
                        break
                language, conflict = resolution(proofs)
                if language != "und" or conflict:
                    break
            except SourceError as error:
                if (
                    error.outcome in {"rate_limit", "authorization", "configuration"}
                    or len(errors) >= 3
                ):
                    raise
                errors.append({"host": "pesquisador", "outcome": error.outcome})
                metadata["failures"] = len(errors)
                report("source_error", str(error))
                if broad:
                    raise
        language, conflict = resolution(proofs)
        if errors and language == "und" and not conflict:
            raise SourceError(
                "unavailable",
                "Há fontes que não puderam ser conferidas; a faixa permanece pendente para retomada.",
            )
        personal = any(p.get("matching_rule") == PERSONAL_MATCH for p in proofs)
        payload = {
            "matched": language != "und" or conflict,
            "scope": "song" if personal else "recording",
            "method": "codex_web",
            "language": language,
            "conflict": conflict,
            "matching_rule": PERSONAL_MATCH if personal else "recording_identity",
            "llm_verified": language != "und",
            "llm_evidence_checked": bool(proofs),
            "llm_candidate": candidate,
            "llm_version": LLM_VERSION,
            "verifier_version": VERIFIER_VERSION,
            "llm_model": tiers[-1]["model"] if tiers else self.options.get("model", ""),
            "llm_effort": self.options.get("effort", ""),
            "llm_usage": metadata["usage"],
            "search_tiers": tiers,
            "verified_sources": proofs,
            "source_errors": errors,
            "reason": (
                "Idioma identificado na letra ou metadado da música com fonte conferida."
                if language != "und"
                else (
                    "Fontes divergentes; idioma permanece pendente."
                    if conflict
                    else "Motores principais e pesquisa web ampliada concluídos sem letra ou metadado suficientes."
                )
            ),
        }
        source_url = next(
            (
                p["url"]
                for p in proofs
                if p.get("language") == language and p.get("url")
            ),
            proofs[0]["url"] if proofs else "https://chatgpt.com/codex",
        )
        return payload, source_url, metadata
