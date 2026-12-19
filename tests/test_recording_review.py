from app.config import Settings
from app.enrichment import same_recording, version_terms
from app.main import create_app
from app.models import Track
from app.routes_review import language_changes
from app.enrichment import choose_lyrics
from types import SimpleNamespace
import pytest


def test_lyrics_secondary_credits_can_be_omitted_only_with_exact_context():
    track = SimpleNamespace(
        title="Domain",
        artists=[{"name": "Main"}, {"name": "Producer"}],
        duration_ms=180000,
        album="Album",
    )
    candidate = {
        "id": 1,
        "trackName": "Domain",
        "artistName": "Main",
        "albumName": "Album",
        "duration": 180,
        "plainLyrics": "Words from the recording",
    }
    assert choose_lyrics(track, [candidate]) is None
    assert choose_lyrics(track, [candidate], allow_primary_credit=True) == candidate
    for changes in (
        {"albumName": "Another album"},
        {"duration": 183},
        {"duration": None},
        {"trackName": "Domain - Live"},
        {"artistName": "Other"},
        {"artistName": "Main & Another Guest"},
        {"albumName": ""},
    ):
        assert (
            choose_lyrics(track, [{**candidate, **changes}], allow_primary_credit=True)
            is None
        )
    ambiguous = {
        **candidate,
        "id": 2,
        "plainLyrics": "Different words from another recording",
    }
    assert (
        choose_lyrics(track, [candidate, ambiguous], allow_primary_credit=True) is None
    )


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
