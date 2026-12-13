from app.config import Settings
from app.enrichment import same_recording, version_terms
from app.main import create_app
from app.models import Track
from app.routes_review import language_changes
import pytest


def test_recording_identity_handles_punctuation_features_and_versions():
    track = Track(
        uri="local:identity",
        title="Canção! (feat. Guest)",
        artists=[{"name": "Main"}, {"name": "Guest"}],
        duration_ms=180000,
    )
    assert same_recording(track, "Cancao feat Guest", ["Main, Guest"], 181000)
    assert not same_recording(track, "Cancao - Live", ["Main", "Guest"], 180000)
    assert not same_recording(track, "Cancao feat Guest", ["Other", "Guest"], 180000)
    assert not same_recording(track, "Cancao feat Guest", ["Main", "Guest"], 184000)
    assert version_terms("Alive") == set()
    assert version_terms("Track - Cover") == {"cover"}
    track.title = "Cancao - Remix A"
    assert not same_recording(track, "Cancao - Remix B", ["Main", "Guest"])


def test_portuguese_queue_only_changes_explicit_uncertain_variant(tmp_path):
    app = create_app(Settings(tmp_path))
    db = app.state.db
    with db.session() as session:
        session.add_all(
            [
                Track(uri="local:pt", title="Language input", language="pt"),
                Track(uri="local:und", title="Unknown input", language="und"),
                Track(
                    uri="local:confirmed",
                    title="Manual input",
                    language="pt",
                    status="confirmed",
                ),
            ]
        )
    with db.session() as session:
        changes = language_changes(session, ["local:pt"])
        assert changes[0][1].language == "pt-BR"
        assert changes[0][0].manual_language == ""
        for uri in ["local:und", "local:confirmed"]:
            with pytest.raises(ValueError):
                language_changes(session, [uri])
    db.engine.dispose()
