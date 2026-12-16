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
