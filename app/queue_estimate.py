"""Previsão aproximada pelo histórico local, sem executar consultas externas."""

from collections import Counter
from statistics import median, quantiles
import time

from sqlalchemy import func, select

from app.models import Evidence, SourceAttempt, Track
from app.providers import PROVIDERS, analysis_workers

# Intervalos efetivamente usados pelos coletores, por requisição.
INTERVALS = {
    "musicbrainz": 1.0,
    "listenbrainz": 1.1,
    "discogs": 1.1,
    "lrclib": 0.25,
    "genius_web": 2.0,
}


def build_estimate(session, settings, pending):
    workers = analysis_workers(settings)
    sources = {}
    for provider, count in pending.items():
        if not count:
            continue
        # Lotes ListenBrainz compartilham início e duração: não multiplicar esse
        # tempo por cada faixa do mesmo lote. Falhas com requisição também contam.
        rows = session.execute(
            select(
                func.max(SourceAttempt.duration_ms),
                func.sum(SourceAttempt.request_count),
                func.count(),
            )
            .where(SourceAttempt.provider == provider, SourceAttempt.duration_ms > 0)
            .group_by(SourceAttempt.job_id, SourceAttempt.started_at)
            .having(func.sum(SourceAttempt.request_count) > 0)
            .order_by(func.max(SourceAttempt.id).desc())
            .limit(200)
        ).all()
        samples = [
            duration / 1000 / (size if provider == "listenbrainz" else 1)
            for duration, requests, size in rows
        ]
        requests = [
            requests / (size if provider == "listenbrainz" else 1)
            for duration, requests, size in rows
        ]
        if samples:
            low, _, high = (
                quantiles(samples, n=4, method="inclusive")
                if len(samples) > 1
                else [samples[0]] * 3
            )
            interval = (
                (5.0 if settings.lastfm_mode == "web" else 0.5)
                if provider == "lastfm"
                else INTERVALS[provider]
            )
            floor = median(requests) * interval
            low = max(low / workers[provider], floor)
            high = max(high / workers[provider], floor, low)
        else:
            low = high = None
        sources[provider] = {
            "pending": count,
            "low": low,
            "high": high,
            "samples": len(samples),
        }
    return {"sources": sources, "method": "local_history", "sample_limit": 200}


def selection_estimate(session, settings, selection):
    from app.analysis import Analyzer, selected_tracks

    tracks = list(session.scalars(selected_tracks(select(Track), selection)))
    tracks = [t for t in tracks if not t.local and t.uri.startswith("spotify:track:")]
    saved = {}
    if tracks:
        # Limitar à seleção sem carregar evidências de toda a biblioteca.
        query = select(Evidence).where(
            Evidence.track_uri.in_(selected_tracks(select(Track.uri), selection))
        )
        for item in session.scalars(query):
            saved.setdefault(item.track_uri, {})[item.provider] = item
    counts = Counter()
    for track in tracks:
        counts.update(
            Analyzer.pending_sources(track, saved.get(track.uri, {}), PROVIDERS)
        )
    return build_estimate(session, settings, counts)


def estimate_range(estimate, execution=None):
    if estimate is None:
        return None
    execution = execution or {}
    counters = execution.get("providers", {})
    ranges, missing, paused = {}, [], []
    for provider, source in estimate["sources"].items():
        count = source["pending"]
        counter = counters.get(provider, {})
        if counter.get("total") is not None:
            # A fila também encerra tarefas vindas de cache. Usar o menor dos
            # dois totais evita cobrar o cache como nova consulta; é conservador
            # enquanto ainda há tarefas salvas sendo encerradas.
            count = min(count, max(0, counter["total"] - counter.get("completed", 0)))
        if not count:
            continue
        if counter.get("state") == "paused":
            paused.append(provider)
        if source["low"] is None:
            missing.append(provider)
            continue
        wait = max(0, float(counter.get("retry_at") or 0) - time.time())
        ranges[provider] = [source["low"] * count + wait, source["high"] * count + wait]
    low = max((v[0] for v in ranges.values()), default=0)
    high = max((v[1] for v in ranges.values()), default=0)
    # As filas são paralelas. ListenBrainz pode esperar a identidade do MB:
    # considerar a soma só no limite superior dessa dependência.
    if "listenbrainz" in ranges and "musicbrainz" in ranges:
        high = max(high, ranges["listenbrainz"][1] + ranges["musicbrainz"][1])
    return {
        "low_seconds": round(low),
        "high_seconds": round(high),
        "missing": missing,
        "paused": paused,
        "limited_history": any(s["samples"] < 10 for s in estimate["sources"].values()),
        "samples": sum(s["samples"] for s in estimate["sources"].values()),
    }
