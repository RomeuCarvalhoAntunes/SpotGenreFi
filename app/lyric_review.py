"""Revisão de idioma por palavras da letra original: guarda só contagens e hashes."""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import hashlib
import re
import time
from sqlalchemy import select
from app.db import get_setting, set_setting
from app.domain import LANGUAGES
from app.evidence import SourceError, save_result
from app.jobs import check_stop
from app.models import Evidence, Track
from app.track_data import recording_key

REVIEW_VERSION = "lyric-word-review-3"
REVIEW_VERSIONS = {"lyric-word-review-1", "lyric-word-review-2", REVIEW_VERSION}
PROVIDER = "lyrics_semantic_review"


def analyze_spans(word_count, spans):
    if type(word_count) is not int or word_count < 1 or not isinstance(spans, list):
        raise SourceError(
            "invalid_response", "Contagem de palavras inválida na revisão."
        )
    counts, position, vocalizations, uncertain = Counter(), 0, 0, 0
    for span in spans:
        if not isinstance(span, dict) or set(span) != {
            "start",
            "end",
            "language",
            "kind",
        }:
            raise SourceError("invalid_response", "Intervalo de palavras inválido.")
        start, end, code, kind = (span[k] for k in ("start", "end", "language", "kind"))
        if (
            type(start) is not int
            or type(end) is not int
            or start != position
            or not start < end <= word_count
        ):
            raise SourceError(
                "invalid_response",
                "Palavras ausentes, sobrepostas ou inventadas na revisão.",
            )
        size = end - start
        position = end
        if (
            kind == "language"
            and code in LANGUAGES
            and code not in {"und", "mul", "zxx", "pt-BR", "pt-PT"}
        ):
            counts[code] += size
        elif kind == "vocalization" and code == "und":
            vocalizations += size
        elif kind == "uncertain" and code == "und":
            uncertain += size
        else:
            raise SourceError("invalid_response", "Idioma ou tipo de palavra inválido.")
    if position != word_count:
        raise SourceError("invalid_response", "A revisão não cobriu toda a letra.")
    ranked = sorted(counts.items(), key=lambda x: (-x[1], x[0]))
    winner, first = ranked[0] if ranked else ("und", 0)
    second = ranked[1][1] if len(ranked) > 1 else 0
    # Predominância é a maior participação, não a exigência arbitrária de 50%.
    # Palavras incertas não podem ser suficientes para inverter a liderança.
    language = (
        winner if first > second + uncertain else "mul" if len(ranked) > 1 else "und"
    )
    meaningful = sum(counts.values()) + uncertain
    return {
        "language": language,
        "languages": dict(sorted(counts.items())),
        "analyzed_words": word_count,
        "language_bearing_words": meaningful,
        "vocalization_words": vocalizations,
        "uncertain_words": uncertain,
        "dominant_share": round(first / meaningful, 4) if meaningful else 0,
        "runner_up_share": round(second / meaningful, 4) if meaningful else 0,
        "analysis_method": "semantic_token_spans",
        "language_review_version": REVIEW_VERSION,
        "reason": (
            "Idioma dominante calculado pela contagem de palavras da letra original; vocalizações sem vocabulário não determinam idioma."
            if language not in {"und", "mul"}
            else "A contagem de palavras não distinguiu uma predominância segura."
        ),
    }


def trusted_review(track, evidence):
    for item in evidence:
        p = item.payload
        if (
            item.provider != PROVIDER
            or item.error
            or p.get("matched") is not True
            or p.get("_identity") != recording_key(track)
            or p.get("language_review_version") not in REVIEW_VERSIONS
            or p.get("language_review_verified") is not True
            or not p.get("source_text_hash")
        ):
            continue
        identity = p.get("record_id")
        if (
            type(identity) is int
            and identity > 0
            and item.url == f"https://lrclib.net/api/get/{identity}"
            and p.get("language") in LANGUAGES
        ):
            return item
    return None


def review_pending_lyrics(service, job_id, uris):
    from app.language_llm_client import CodexLanguageClient
    from app.enrichment import choose_lyrics
    from app.language_decisions import apply_language

    with service.db.session() as session:
        tracks = list(
            session.scalars(
                select(Track).where(
                    Track.uri.in_(uris),
                    Track.local.is_(False),
                    Track.language.in_(["und", "mul"]),
                )
            )
        )
        sources = {
            e.track_uri: e
            for e in session.scalars(
                select(Evidence).where(
                    Evidence.track_uri.in_(uris), Evidence.provider == "lrclib"
                )
            )
        }
        options = get_setting(session, "language_llm_options", {})
        reviews = {
            e.track_uri: e
            for e in session.scalars(
                select(Evidence).where(
                    Evidence.track_uri.in_(uris), Evidence.provider == PROVIDER
                )
            )
        }
        tracks = [
            track
            for track in tracks
            if not (
                (review := reviews.get(track.uri))
                and not review.error
                and review.payload.get("_identity") == recording_key(track)
                and review.payload.get("language_review_version") == REVIEW_VERSION
                and review.payload.get("record_id")
                == (
                    sources.get(track.uri).payload.get("record_id")
                    if sources.get(track.uri)
                    else None
                )
            )
        ]

    def fetch(track):
        check_stop(service.cancel_event)
        source = sources.get(track.uri)
        record = source.payload.get("record_id") if source else None
        if type(record) is not int or record < 1:
            return track, None, "missing_record"
        try:
            service.enricher.context.metadata = {}
            item = service.enricher.request(f"https://lrclib.net/api/get/{record}")
            selected = choose_lyrics(
                track, [item] if item else [], allow_primary_credit=True
            )
            if not selected or selected.get("instrumental") is True:
                return track, None, "identity_or_instrumental_conflict"
            text = selected.get("plainLyrics") or selected.get("syncedLyrics") or ""
            text = re.sub(r"\[[^\]]*\]", " ", text)
            words = re.findall(r"[^\W\d_]+(?:['’\-][^\W\d_]+)*", text, re.UNICODE)
            if not words:
                return track, None, "empty_lyrics"
            segments = []
            for line in text.splitlines():
                line_words = re.findall(
                    r"[^\W\d_]+(?:['’\-][^\W\d_]+)*", line, re.UNICODE
                )
                for offset in range(0, len(line_words), 1):
                    part = line_words[offset : offset + 1]
                    segments.append(
                        {
                            "id": str(len(segments)),
                            "text": " ".join(part),
                            "context": " ".join(line_words),
                            "word_count": len(part),
                        }
                    )
            digest = hashlib.sha256(" ".join(words).encode()).hexdigest()
            return (
                track,
                {
                    "record_id": record,
                    "tokens": words,
                    "segments": segments,
                    "hash": digest,
                },
                None,
            )
        except SourceError as error:
            return track, None, error.outcome

    with ThreadPoolExecutor(max_workers=4) as pool:
        fetched = list(pool.map(fetch, tracks))
    pending = []
    results = {}
    failures = {}
    with service.db.session() as session:
        for track, data, error in fetched:
            if error:
                failures[track.uri] = error
                continue
            key = "lyric_review:" + REVIEW_VERSION + ":" + data["hash"]
            cached = get_setting(session, key)
            if cached:
                results[track.uri] = (data, cached)
            else:
                pending.append((track, data, key))
    client = CodexLanguageClient(service.codex_account)
    for offset in range(0, len(pending), 3):
        group = pending[offset : offset + 3]
        songs = [
            {"id": track.uri, "segments": data["segments"]}
            for track, data, key in group
        ]
        try:
            analyses, metadata = client.review_lyric_tokens(
                songs,
                options.get("model", ""),
                options.get("effort", ""),
                service.cancel_event,
                service.enricher.provider_events["codex_language"],
                lambda state, message: None,
            )
        except SourceError as error:
            for track, data, key in group:
                failures[track.uri] = error.outcome
            if error.outcome in {"rate_limit", "authorization", "configuration"}:
                break
            continue
        with service.db.session() as session:
            for track, data, key in group:
                result = {
                    **analyses[track.uri],
                    "review_model": metadata.get("model", options.get("model", "")),
                }
                set_setting(session, key, result)
                results[track.uri] = (data, result)
    changed = 0
    with service.db.session() as session:
        for track in tracks:
            if track.uri not in results:
                continue
            data, result = results[track.uri]
            payload = {
                **result,
                "matched": True,
                "scope": "recording",
                "_identity": recording_key(track),
                "_schema": 2,
                "record_id": data["record_id"],
                "source_text_hash": data["hash"],
                "language_review_verified": True,
            }
            save_result(
                session,
                track.uri,
                PROVIDER,
                "matched",
                payload,
                f'https://lrclib.net/api/get/{data["record_id"]}',
                job_id=job_id,
                metadata={"requests": 1},
            )
            session.flush()
            current = session.get(Track, track.uri)
            evidence = list(
                session.scalars(select(Evidence).where(Evidence.track_uri == track.uri))
            )
            changed += apply_language(session, current, evidence, strict=True)
    return {
        "selected": len(tracks),
        "reviewed": len(results),
        "changed": changed,
        "failures": dict(Counter(failures.values())),
    }
