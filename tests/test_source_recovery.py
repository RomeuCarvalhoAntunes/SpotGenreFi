"""Falhas de serviço são eventos do domínio, sem simular respostas HTTP."""

from app.analysis import Analyzer
from app.config import Settings
from app.evidence import SourceError
from app.main import create_app


def test_transient_unavailability_recovers_before_pausing_source(tmp_path):
    app = create_app(Settings(tmp_path))
    service = app.state.service
    service.running_job = "domain-operation"
    service.execution = {
        "providers": {"musicbrainz": {"state": "ready", "done": 0, "errors": 0}}
    }
    analyzer = Analyzer(service, service.running_job, providers=["musicbrainz"])
    events = []
    error = SourceError("unavailable", "Serviço temporariamente indisponível.", 503)
    report = lambda state, message: events.append((state, message))

    analyzer.source_error("musicbrainz", error, report)
    assert not service.enricher.provider_events["musicbrainz"].is_set()
    assert events[-1][0] == "waiting" and "30s" in events[-1][1]
    analyzer.source_error("musicbrainz", error, report)
    assert not service.enricher.provider_events["musicbrainz"].is_set()
    assert "60s" in events[-1][1]
    # Uma resposta válida entre falhas impede a pausa prematura.
    service.enricher.recovered("musicbrainz")
    analyzer.source_error("musicbrainz", error, report)
    assert "1/3" in events[-1][1]
    analyzer.source_error("musicbrainz", error, report)
    analyzer.source_error("musicbrainz", error, report)
    assert service.enricher.provider_events["musicbrainz"].is_set()
    assert service.execution["providers"]["musicbrainz"]["state"] == "paused"
    service.enricher.reset_sources()
    assert not service.enricher.provider_events["musicbrainz"].is_set()
    assert service.enricher.unavailable_counts == {}
    app.state.db.engine.dispose()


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


def test_one_refused_page_does_not_disable_all_other_catalogue_pages(tmp_path):
    app = create_app(Settings(tmp_path))
    service = app.state.service
    service.running_job = "domain-operation"
    service.execution = {
        "providers": {"lastfm": {"state": "ready", "done": 0, "errors": 0}}
    }
    analyzer = Analyzer(service, service.running_job, providers=["lastfm"])
    error = SourceError("request_blocked", "Página recusada.", 406)
    for _ in range(2):
        analyzer.source_error("lastfm", error, lambda *args: None)
        assert not service.enricher.provider_events["lastfm"].is_set()
    assert service.enricher.blocked_counts["lastfm"] == 2
    service.enricher.context.metadata = {"blocked_cache_hit": True}
    analyzer.source_error("lastfm", error, lambda *args: None)
    assert service.enricher.blocked_counts["lastfm"] == 2
    service.enricher.context.metadata = {}
    analyzer.source_error("lastfm", error, lambda *args: None)
    assert service.enricher.provider_events["lastfm"].is_set()
    assert service.execution["providers"]["lastfm"]["outcome"] == "request_blocked"
    service.db.engine.dispose()
