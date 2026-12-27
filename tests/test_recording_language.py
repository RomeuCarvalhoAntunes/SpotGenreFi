from types import SimpleNamespace
import pytest
from sqlalchemy import select
from app.config import Settings
from app.main import create_app
from app.models import Track, Evidence, Job, LanguageDecision
from app.artist_language import save_vocal_profile, apply_primary_artist_fallback
from app.recording_language import lookup_recording_languages
from app.language_llm_sources import LanguageSourceVerifier
from app.lyric_document import declared_track_metadata
from app.evidence import SourceError
from app.language_detection import LANGUAGE_ANALYSIS_VERSION


def setup(tmp_path):
    service = create_app(Settings(tmp_path)).state.service
    with service.db.session() as session:
        session.add(Job(id="lookup", kind="classify"))
        session.add(
            Track(
                uri="spotify:track:" + "a" * 22,
                title="Example",
                artists=[{"name": "Singer", "id": "singer"}, {"name": "Guest"}],
                isrc="USABC1234567",
            )
        )
    return service, "spotify:track:" + "a" * 22


def page(track, *, language="English", isrc=None, identity=None):
    return f'<h1>{track.title} Spotify streams</h1><a href="https://open.spotify.com/track/{identity or "a" * 22}">Spotify</a><dl><div><dt>Language</dt><dd>{language}</dd></div><div><dt>ISRC</dt><dd>{isrc or track.isrc}</dd></div></dl>'


def test_recording_metadata_requires_exact_id_title_isrc_and_explicit_language():
    t = SimpleNamespace(
        uri="spotify:track:" + "a" * 22, title="Example", isrc="USABC1234567"
    )
    url = "https://spotify.checkleaked.cc/tracks/" + "a" * 22
    assert declared_track_metadata(t, page(t), url)["language"] == "en"
    for body in (
        page(t, identity="b" * 22),
        page(t, isrc="USABC1234568"),
        page(t, language="Unknown"),
        page(t) + "<dl><dt>Language</dt><dd>Spanish</dd></dl>",
        page(t).replace("Example", "Other"),
    ):
        assert declared_track_metadata(t, body, url) is None
    assert (
        declared_track_metadata(t, page(t), url.replace("/tracks/", "/other/")) is None
    )


def test_mc_credit_variant_is_only_a_personal_match_and_never_another_artist():
    from app.lyric_identity import identity_rule

    t = SimpleNamespace(
        title="Example", artists=[{"name": "Matheuzinho"}], duration_ms=0
    )
    assert identity_rule(t, "Example", ["MC Matheuzinho"]) == ""
    assert (
        identity_rule(t, "Example", ["MC Matheuzinho"], relaxed=True)
        == "title_primary_artist"
    )
    assert identity_rule(t, "Example", ["MC Other"], relaxed=True) == ""


def test_completed_recording_negatives_are_cached(tmp_path, monkeypatch):
    service, uri = setup(tmp_path)
    calls = []
    monkeypatch.setattr(LanguageSourceVerifier, "verify", lambda *a: calls.append(1))
    lookup_recording_languages(service, "lookup", [uri])
    assert lookup_recording_languages(service, "lookup", [uri])["cached"] == 1
    assert len(calls) == 1


def test_recording_errors_stop_after_three_attempts_and_preserve_unknown(
    tmp_path, monkeypatch
):
    service, uri = setup(tmp_path)
    calls = []

    def failure(*a):
        calls.append(1)
        raise SourceError("unavailable", "Unavailable", 503)

    monkeypatch.setattr(LanguageSourceVerifier, "verify", failure)
    for _ in range(4):
        lookup_recording_languages(service, "lookup", [uri])
    assert len(calls) == 3
    with service.db.session() as session:
        assert session.get(Track, uri).language == "und"


def test_primary_vocal_rule_is_personal_preserves_mixture_and_excludes_guests(tmp_path):
    service, uri = setup(tmp_path)
    with service.db.session() as session:
        t = session.get(Track, uri)
        save_vocal_profile(
            session,
            t.artists[1],
            "es",
            "https://example.org/guest",
            "Canta habitualmente em espanhol.",
        )
    assert apply_primary_artist_fallback(service, "lookup", [uri])["changed"] == 0
    with service.db.session() as session:
        t = session.get(Track, uri)
        save_vocal_profile(
            session,
            t.artists[0],
            "en",
            "https://example.org/singer",
            "Canta habitualmente em inglês.",
        )
        session.add(
            Evidence(
                track_uri=uri,
                provider="lrclib",
                payload={
                    "matched": True,
                    "language": "mul",
                    "language_analysis_version": LANGUAGE_ANALYSIS_VERSION,
                },
            )
        )
    assert apply_primary_artist_fallback(service, "lookup", [uri])["changed"] == 1
    assert apply_primary_artist_fallback(service, "lookup", [uri])["changed"] == 0
    with service.db.session() as session:
        decision = session.get(LanguageDecision, uri)
        assert decision.language == "en" and decision.state == "personal"
        assert (
            session.scalar(
                select(Evidence).where(Evidence.provider == "lrclib")
            ).payload["language"]
            == "mul"
        )
        assert session.get(Track, uri).genre_id is None
