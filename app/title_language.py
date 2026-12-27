"""Último recurso opcional: regra pessoal sobre o texto do título, sem rede."""

from collections import defaultdict
from functools import lru_cache
import hashlib
import re

from sqlalchemy import select

from app.db import bump, get_setting, set_setting
from app.evidence import fresh, save_result
from app.language_detection import LANGUAGE_ANALYSIS_VERSION, language_detector
from app.language_metadata import METADATA_LANGUAGE_VERSION
from app.language_resolution import resolve_language
from app.models import Evidence, Track
from app.providers import LRCLIB_QUERY_VERSION
from app.track_data import recording_key
from app.taxonomy import normalize
from app.lyric_identity import VERSION_WORDS

TITLE_RULE_VERSION = "title-language-4"
TITLE_PROVIDER = "title_language"
TITLE_ORIGIN = "Regra pessoal · idioma do título"


def clean_title(title):
    text = re.sub(
        r"\([^)]*\)|\[[^]]*\]",
        lambda m: " " if VERSION_WORDS.search(normalize(m.group())) else m.group(),
        title or "",
    )
    text = re.split(
        r"\s+[-–—]\s+(?=(?:\d{4}\s+)?(?:live\b|ao vivo\b|remix\b|remaster\w*\b|radio\b|acoustic\b|ac[uú]stic[oa]\b|original mix\b|extended\b))",
        text,
        maxsplit=1,
        flags=re.I,
    )[0]
    text = re.split(r"\s+(?:feat\.?|ft\.?|featuring)\s+", text, maxsplit=1, flags=re.I)[
        0
    ]
    # Créditos do remixer também não pertencem ao idioma do título.
    text = re.split(
        r"\s+[-–—]\s+(?=[^\n]*\b(?:remix|radio edit|radio version|acoustic|ao vivo)\b)",
        text,
        maxsplit=1,
        flags=re.I,
    )[0]
    return re.sub(r"\s+", " ", text).strip()


# Pontuações relativas entre modelos, não probabilidades do idioma da letra.
SINGLE_WORD_LIMITS = (0.50, 0.15, 1.50)
PHRASE_LIMITS = (0.20, 0.025, 1.15)


@lru_cache(maxsize=1)
def title_detector():
    from lingua import Language, LanguageDetectorBuilder

    # Idiomas próximos competem para evitar forçar todo título para pt/en.
    return LanguageDetectorBuilder.from_languages(
        Language.ENGLISH,
        Language.PORTUGUESE,
        Language.SPANISH,
        Language.FRENCH,
        Language.ITALIAN,
        Language.GERMAN,
        Language.DUTCH,
    ).build()


@lru_cache(maxsize=4096)
def infer_title(title):
    text = clean_title(title)
    words = re.findall(r"[^\W\d_]+(?:['’\-][^\W\d_]+)*", text, re.UNICODE)
    word_count = len(words)
    base = {
        "rule_version": TITLE_RULE_VERSION,
        "inferred": True,
        "method": "title_text_inference",
        "title_text_hash": hashlib.sha256(text.encode()).hexdigest(),
        "scope": "recording",
        "title_word_count": word_count,
        "detector_profile": "western_short_titles_with_global_guard",
    }

    def unmatched(code, reason, **details):
        return {
            **base,
            **details,
            "matched": False,
            "language": "und",
            "reason_code": code,
            "reason": reason,
        }

    if not words:
        return unmatched("no_text", "Título sem palavras; regra não aplicada.")
    if re.search(r"\binstrumental\b", title or "", re.I):
        return {
            **base,
            "matched": True,
            "language": "zxx",
            "instrumental": True,
            "reason_code": "explicit_instrumental_title",
            "reason": "Ausência de canto inferida pela indicação explícita Instrumental no título cadastrado; regra pessoal, sem análise de áudio.",
        }
    global_ranked = language_detector().compute_language_confidence_values(text)
    if len(global_ranked) >= 2:
        global_code = global_ranked[0].language.iso_code_639_1.name.lower()
        if (
            global_code not in {"pt", "en"}
            and global_ranked[0].value >= 0.70
            and global_ranked[0].value >= global_ranked[1].value * 2
        ):
            return unmatched(
                "other_language",
                "O texto indica outro idioma; esta regra pessoal aceita apenas português ou inglês.",
                candidate_title_language=global_code,
            )
    ranked = title_detector().compute_language_confidence_values(text)
    if len(ranked) < 2:
        return unmatched(
            "ambiguous_title", "Texto insuficiente para distinguir o idioma do título."
        )
    code = ranked[0].language.iso_code_639_1.name.lower()
    first, second = ranked[0].value, ranked[1].value
    single_word = len(set(w.casefold() for w in words)) == 1
    minimum, gap, ratio = SINGLE_WORD_LIMITS if single_word else PHRASE_LIMITS
    details = {
        "candidate_title_language": code,
        "detector_score": round(first, 4),
        "runner_up_score": round(second, 4),
    }
    if code not in {"pt", "en"}:
        return unmatched(
            "other_language",
            "O texto não indica português ou inglês; regra pessoal não aplicada.",
            **details,
        )
    if first < minimum or first - second < gap or first < second * ratio:
        return unmatched(
            "ambiguous_title",
            "O idioma do título permanece ambíguo entre os idiomas comparados.",
            **details,
        )
    return {
        **base,
        **details,
        "matched": True,
        "language": "pt-BR" if code == "pt" else "en",
        "detected_title_language": code,
        "reason_code": "single_word" if single_word else "phrase",
        "reason": "Idioma inferido pelo texto do título pela regra pessoal. Títulos de uma palavra também são aceitos quando distinguíveis. Não é confirmação pelo áudio ou pela letra.",
    }


def title_candidates(session, selection=None):
    from app.language_decisions import unresolved_query
    from app.language_llm import llm_pending
    from app.language_web import web_pending
    from app.wikidata_direct import direct_pending

    tracks = list(session.scalars(unresolved_query().order_by(Track.uri)))
    if selection is not None:
        from app.analysis import selected_tracks

        allowed = set(session.scalars(selected_tracks(select(Track.uri), selection)))
        tracks = [track for track in tracks if track.uri in allowed]
    by_track = defaultdict(dict)
    for source in session.scalars(
        select(Evidence).where(Evidence.track_uri.in_([t.uri for t in tracks]))
    ):
        by_track[source.track_uri][source.provider] = source
    pending = (
        {
            t.uri
            for finder in (llm_pending, web_pending, direct_pending)
            for t in finder(session)
        }
        if tracks
        else set()
    )
    candidates, potential, error_ready, matched_titles = [], 0, 0, 0
    for track in tracks:
        potential += bool(re.search(r"[^\W\d_]", track.title, re.UNICODE))
        result = infer_title(track.title)
        if not result.get("matched"):
            from app.title_semantics import cached_title_result

            result = cached_title_result(session, track.title) or result
        if not result.get("matched"):
            continue
        matched_titles += 1
        sources = by_track[track.uri]
        actual = resolve_language(
            track,
            [source for name, source in sources.items() if name != TITLE_PROVIDER],
            strict=True,
        )
        if actual.language != "und" or actual.conflict:
            continue
        failed = sorted(
            name
            for name, source in sources.items()
            if name
            in {
                "lrclib",
                "musicbrainz",
                "lastfm",
                "codex_language",
                "vagalume_language",
                "wikidata_direct",
            }
            and source.error
            and source.payload.get("_identity", recording_key(track))
            == recording_key(track)
        )
        if failed:
            # Opt-in: uma falha permite a regra pessoal, mas nunca vira evidência
            # positiva do serviço que falhou nem oculta seu diagnóstico.
            result = {
                **result,
                "after_source_error": True,
                "fallback_errors": failed,
                "reason": "Idioma inferido pelo texto do título após erro de consulta, pela regra pessoal. Não é confirmação pela letra; a falha da fonte permanece registrada.",
            }
            error_ready += 1
        else:
            if track.uri in pending:
                continue
            if any(
                not sources.get(name) or not fresh(sources[name], track=track)
                for name in ("lrclib", "musicbrainz", "lastfm")
            ):
                continue
            lrc, mb = sources["lrclib"].payload, sources["musicbrainz"].payload
            if (
                lrc.get("matched")
                and lrc.get("language_analysis_version") != LANGUAGE_ANALYSIS_VERSION
            ):
                continue
            if (
                not lrc.get("matched")
                and lrc.get("query_version") != LRCLIB_QUERY_VERSION
            ):
                continue
            # Mesma compatibilidade usada pela fila de metadados: a análise
            # antiga já concluída sem obras/candidatos não precisa ser refeita.
            legacy_metadata_negative = (
                mb.get("language_metadata_version") == "work-language-1"
                and not mb.get("language_metadata_work_ids")
                and not mb.get("language_metadata_candidates")
                and not mb.get("language_metadata_ambiguous")
                and not mb.get("language")
            )
            if (
                mb.get("matched")
                and mb.get("language_metadata_version") != METADATA_LANGUAGE_VERSION
                and not legacy_metadata_negative
            ):
                continue
        candidates.append((track, result))
    return candidates, {
        "potential": potential,
        "ready": len(candidates),
        "error_ready": error_ready,
        "ambiguous": len(tracks) - matched_titles,
        "text_pending": potential - matched_titles,
        "waiting_sources": matched_titles - len(candidates),
        "version": TITLE_RULE_VERSION,
    }


def apply_title_fallback(service, job_id, *, selection=None, in_queue=False):
    from app.jobs import check_stop
    from app.language_decisions import apply_language, language_summary

    check_stop(service.cancel_event)
    if not in_queue:
        service.progress(
            job_id, stage="Última etapa · inferindo idioma pelo texto do título"
        )
    if not in_queue and service.execution.get("title_fallback"):
        from app.title_semantics import prepare_title_semantics

        prepare_title_semantics(service, job_id, selection=selection)
    previous = service.execution.get("title_fallback_report", {})
    with service.db.session() as session:
        candidates, summary = title_candidates(
            session,
            service.execution.get("selection") if selection is None else selection,
        )
        limit = service.execution.get("title_fallback_limit")
        if limit is not None:
            candidates = candidates[: max(0, limit - previous.get("applied", 0))]
        applied, after_error = 0, 0
        completed = []
        for track, payload in candidates:
            check_stop(service.cancel_event)
            save_result(
                session,
                track.uri,
                TITLE_PROVIDER,
                "matched",
                {**payload, "_identity": recording_key(track), "_schema": 2},
                "",
                job_id=job_id,
                metadata={"requests": 0},
            )
            session.flush()
            evidence = list(
                session.scalars(select(Evidence).where(Evidence.track_uri == track.uri))
            )
            changed = apply_language(session, track, evidence, strict=True)
            applied += changed
            after_error += bool(changed and payload.get("after_source_error"))
            if changed and in_queue:
                completed.append(track)
        summary["applied"] = previous.get("applied", 0) + applied
        summary["applied_after_error"] = (
            previous.get("applied_after_error", 0) + after_error
        )
        if applied:
            bump(session)
        report = get_setting(session, "language_report:" + job_id)
        if report:
            report = {
                **report,
                "title_fallback": summary,
                "changed": report.get("changed", 0) + applied,
                "after": language_summary(session),
                "catalog_after": language_summary(session, include_local=False),
            }
            set_setting(session, "language_report:" + job_id, report)
            set_setting(session, "language_workflow_report", report)
    for track in completed:
        service.query_event(
            f"title_language:{track.uri}",
            track,
            TITLE_PROVIDER,
            "fallback",
            "Idioma inferido pelo título após erro; seguindo para a próxima música.",
        )
    with service.progress_lock:
        service.execution["title_fallback_report"] = summary
        service._publish_execution()
    return summary
