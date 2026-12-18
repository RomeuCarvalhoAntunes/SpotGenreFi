"""Filas limitadas por fonte; a espera de uma fonte não impede as demais."""

import time

from app.providers import LISTENBRAINZ_BATCH_SIZE, LISTENBRAINZ_BATCH_WAIT


class AnalysisQueue:
    def __init__(self, tracks, workers):
        # Agrupar consultas de contexto mantém álbum/artista no cache durante o uso.
        context_tracks = (
            sorted(
                tracks,
                key=lambda track: (
                    (getattr(track, "artists", None) or [{}])[0]
                    .get("name", "")
                    .casefold(),
                    getattr(track, "album", "").casefold(),
                    track.uri,
                ),
            )
            if {"lastfm", "discogs"} & workers.keys()
            else tracks
        )
        self.queues = {
            name: iter(context_tracks if name in {"lastfm", "discogs"} else tracks)
            for name in workers
            if name != "listenbrainz"
        }
        self.limits = {
            name: min(12, max(1, count * 2)) for name, count in workers.items()
        }
        self.exhausted = set()
        self.deferred = (
            {track.uri: track for track in tracks} if "listenbrainz" in workers else {}
        )
        self.mb_ready = set()
        self.recording_ids = {}
        self.ready_since = None

    @staticmethod
    def pending_count(provider, pending):
        return sum(len(uris) for uris, name in pending.values() if name == provider)

    def next(self, provider, pending):
        if (
            provider in self.exhausted
            or self.pending_count(provider, pending) >= self.limits[provider]
        ):
            return None
        track = next(self.queues[provider], None)
        if track is None:
            self.exhausted.add(provider)
        return track

    def musicbrainz_done(self, uri, payload=None):
        self.mb_ready.add(uri)
        if payload and payload.get("matched"):
            self.recording_ids[uri] = payload.get("recording_id")

    def listenbrainz_batch(self, pending, now=None):
        if self.pending_count("listenbrainz", pending):
            return []
        ready = [
            track
            for uri, track in self.deferred.items()
            if uri in self.mb_ready and self.recording_ids.get(uri)
        ]
        if not ready:
            self.ready_since = None
            return []
        now = time.monotonic() if now is None else now
        if self.ready_since is None:
            self.ready_since = now
        mb_finished = "musicbrainz" in self.exhausted and not self.pending_count(
            "musicbrainz", pending
        )
        if (
            len(ready) < LISTENBRAINZ_BATCH_SIZE
            and not mb_finished
            and now - self.ready_since < LISTENBRAINZ_BATCH_WAIT
        ):
            return []
        batch = ready[:LISTENBRAINZ_BATCH_SIZE]
        for track in batch:
            del self.deferred[track.uri]
        self.ready_since = None
        return batch

    def blocked_listenbrainz(self):
        """Dependência encerrada sem identidade: nenhuma requisição é necessária."""
        blocked = [
            track
            for uri, track in self.deferred.items()
            if uri in self.mb_ready and not self.recording_ids.get(uri)
        ]
        for track in blocked:
            del self.deferred[track.uri]
        return blocked

    def cancel(self):
        self.exhausted.update(self.queues)
        self.deferred.clear()

    def has_work(self, pending):
        return bool(pending or self.deferred or len(self.exhausted) < len(self.queues))
