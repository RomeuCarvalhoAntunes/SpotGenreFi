"""Planejamento de tarefas: nenhuma chamada ou resposta de provedor simulada."""

from types import SimpleNamespace

from app.analysis_queue import AnalysisQueue


def test_slow_musicbrainz_does_not_hold_other_provider_queue():
    tracks = [SimpleNamespace(uri=f"domain:{n}") for n in range(5)]
    plan = AnalysisQueue(tracks, {"musicbrainz": 1, "lrclib": 1, "listenbrainz": 1})
    pending = {}
    for n in range(2):
        track = plan.next("musicbrainz", pending)
        pending[f"mb:{n}"] = ([track.uri], "musicbrainz")
    assert plan.next("musicbrainz", pending) is None
    # A outra fonte percorre toda a seleção, mesmo com os slots MB ocupados.
    completed = []
    while (track := plan.next("lrclib", pending)) is not None:
        completed.append(track.uri)
    assert completed == [track.uri for track in tracks]
    assert len(pending) == 2
    del pending["mb:0"]
    assert plan.next("musicbrainz", pending).uri == tracks[2].uri


def test_listenbrainz_partial_batch_does_not_wait_for_slow_musicbrainz():
    tracks = [SimpleNamespace(uri=f"domain:{n}") for n in range(3)]
    plan = AnalysisQueue(tracks, {"musicbrainz": 1, "listenbrainz": 1})
    plan.musicbrainz_done(
        tracks[0].uri, {"matched": True, "recording_id": "verified-recording"}
    )
    pending = {"mb:slow": ([tracks[1].uri], "musicbrainz")}
    assert plan.listenbrainz_batch(pending, now=100) == []
    assert plan.listenbrainz_batch(pending, now=103) == [tracks[0]]
    assert plan.recording_ids[tracks[0].uri] == "verified-recording"
    assert tracks[1].uri in plan.deferred


def test_batch_limit_and_cancel_preserve_only_inflight_work():
    tracks = [SimpleNamespace(uri=f"domain:{n}") for n in range(15)]
    plan = AnalysisQueue(tracks, {"musicbrainz": 1, "listenbrainz": 1})
    for track in tracks:
        plan.musicbrainz_done(track.uri)
    batch = plan.listenbrainz_batch({}, now=0)
    assert len(batch) == 12 and len(plan.deferred) == 3
    pending = {"batch": ([t.uri for t in batch], "listenbrainz")}
    assert plan.listenbrainz_batch(pending, now=10) == []
    plan.cancel()
    assert plan.next("musicbrainz", pending) is None
    assert not plan.deferred
    assert plan.has_work(pending)
    pending.clear()
    assert not plan.has_work(pending)
