"""Falhas de serviço são eventos do domínio, sem simular respostas HTTP."""

from app.analysis import Analyzer
from app.config import Settings
from app.evidence import SourceError
from app.main import create_app


def test_three_failures_on_different_tracks_never_pause_the_source(tmp_path):
    app = create_app(Settings(tmp_path))
    service = app.state.service
    service.running_job = "domain-operation"
    service.execution = {
        "providers": {"musicbrainz": {"state": "ready", "done": 0, "errors": 0}}
    }
    analyzer = Analyzer(service, service.running_job, providers=["musicbrainz"])
    error = SourceError("unavailable", "Serviço temporariamente indisponível.", 503)
    events = []
    for _ in range(8):
        service.enricher.context.metadata = {"failures": 3}
        analyzer.source_error("musicbrainz", error, lambda *args: events.append(args))
        assert not service.enricher.provider_events["musicbrainz"].is_set()
    assert all(state != "paused" for state, _ in events)
    assert "próxima música" in events[-1][1]
    service.db.engine.dispose()


def test_confirmed_website_block_only_pauses_that_source_without_creating_tags(
    tmp_path,
):
    app = create_app(Settings(tmp_path))
    service = app.state.service
    service.running_job = "domain-operation"
    service.execution = {
        "providers": {
            name: {"state": "ready", "done": 0, "errors": 0}
            for name in ("lastfm", "lrclib")
        }
    }
    analyzer = Analyzer(service, service.running_job, providers=["lastfm", "lrclib"])
    error = SourceError("access_blocked", "Firewall bloqueou a navegação.", 406)
    analyzer.source_error("lastfm", error, lambda *args: None)
    assert service.execution["providers"]["lastfm"]["outcome"] == "access_blocked"
    assert service.enricher.provider_events["lastfm"].is_set()
    assert not service.enricher.provider_events["lrclib"].is_set()
    assert service.execution["providers"]["lrclib"]["state"] == "ready"
    from sqlalchemy import select
    from app.models import Evidence, Track

    with service.db.session() as session:
        assert session.scalar(select(Evidence)) is None
        assert session.scalar(select(Track)) is None
    service.db.engine.dispose()


def test_refused_pages_leave_tracks_pending_without_pausing_source(tmp_path):
    app = create_app(Settings(tmp_path))
    service = app.state.service
    service.running_job = "domain-operation"
    service.execution = {
        "providers": {"lastfm": {"state": "ready", "done": 0, "errors": 0}}
    }
    analyzer = Analyzer(service, service.running_job, providers=["lastfm"])
    for _ in range(8):
        service.enricher.context.metadata = {"failures": 1}
        analyzer.source_error(
            "lastfm",
            SourceError("request_blocked", "Página recusada.", 406),
            lambda *args: None,
        )
        assert not service.enricher.provider_events["lastfm"].is_set()
    service.db.engine.dispose()
