from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import time
from sqlalchemy import select
from app.config import Settings
from app.db import get_setting
from app.main import create_app
from app.models import Evidence, SourceAttempt, Track, Job
from app.track_data import recording_key
from app.evidence import fresh
from app.analysis import Analyzer
from app.enrichment import choose_recording, choose_lyrics, decode_reply


def test_completed_results_never_expire_and_resume_has_no_remote_work(tmp_path):
    from app.providers import PROVIDERS
    from app.genius_web import VERSION as GENIUS_WEB_VERSION

    app = create_app(Settings(tmp_path))
    service = app.state.service
    old = (datetime.now(timezone.utc) - timedelta(days=3650)).isoformat()
    with service.db.session() as session:
        track = Track(uri="local:complete", title="Completed input", album="Album")
        session.add(track)
        session.flush()
        for provider in PROVIDERS:
            session.add(
                Evidence(
                    track_uri=track.uri,
                    provider=provider,
                    fetched_at=old,
                    payload={
                        "matched": False,
                        "_schema": 2,
                        "_identity": recording_key(track),
                        "_album": track.album,
                        "source_fetched_at": old,
                        **(
                            {"genius_web_version": GENIUS_WEB_VERSION}
                            if provider == "genius_web"
                            else {}
                        ),
                        **(
                            {"dependency_missing": True}
                            if provider == "listenbrainz"
                            else {}
                        ),
                    },
                )
            )
    with service.db.session() as session:
        track = session.get(Track, "local:complete")
        saved = {e.provider: e for e in session.scalars(select(Evidence))}
        assert not Analyzer.pending_sources(track, saved, PROVIDERS)
        for provider in PROVIDERS:
            if provider != "listenbrainz":
                assert fresh(saved[provider], track=track)
                saved[provider].payload = {**saved[provider].payload, "matched": True}
                assert fresh(saved[provider], track=track)
        track.title += " - Live"
        assert set(Analyzer.pending_sources(track, saved, PROVIDERS)) == set(PROVIDERS)
        session.rollback()
    job_id = service.start("classify", providers=list(PROVIDERS))
    deadline = time.monotonic() + 5
    while service.work_lock.locked() and time.monotonic() < deadline:
        time.sleep(0.02)
    with service.db.session() as session:
        job = session.get(Job, job_id)
        assert job.state == "done" and job.total == 0
        assert session.scalar(select(SourceAttempt)) is None
        assert get_setting(session, "job:" + job_id)["workload"] == {
            "selected": 1,
            "pending": 0,
            "reused": 1,
        }
    service.db.engine.dispose()


def test_successful_cache_is_reused_even_after_failure_and_old_date(tmp_path):
    app = create_app(Settings(tmp_path))
    db = app.state.db
    with db.session() as session:
        track = Track(
            uri="local:domain",
            title="Domain cache",
            artists=[{"name": "Domain credit"}],
            duration_ms=180000,
            isrc="DOMAINISRC01",
        )
        session.add(track)
        session.flush()
        session.add(
            Evidence(
                track_uri=track.uri,
                provider="musicbrainz",
                payload={
                    "matched": True,
                    "tags": ["pop"],
                    "_identity": recording_key(track),
                },
                fetched_at=(
                    datetime.now(timezone.utc) - timedelta(days=365)
                ).isoformat(),
            )
        )
        session.add(
            SourceAttempt(
                track_uri=track.uri, provider="musicbrainz", outcome="authorization"
            )
        )
    job_id = app.state.service.start(
        "classify", selection={"uris": ["local:domain"]}, providers=["musicbrainz"]
    )
    deadline = time.monotonic() + 5
    while app.state.service.work_lock.locked() and time.monotonic() < deadline:
        time.sleep(0.02)
    with db.session() as session:
        assert session.get(Job, job_id).state == "done"
        counter = get_setting(session, "job:" + job_id)["providers"]["musicbrainz"]
        assert counter["done"] == 0
        assert get_setting(session, "job:" + job_id)["workload"] == {
            "selected": 1,
            "pending": 0,
            "reused": 1,
        }
        assert session.get(Job, job_id).total == 0
        assert len(list(session.scalars(select(SourceAttempt)))) == 1
        track = session.get(Track, "local:domain")
        evidence = session.scalar(select(Evidence))
        assert fresh(evidence, track=track)
        track.title = "Domain cache - Live"
        assert not fresh(evidence, track=track)
    db.engine.dispose()


def test_recording_candidates_do_not_mix_versions_or_conflicting_lyrics():
    track = SimpleNamespace(
        title="Domain", artists=[{"name": "Credit"}], duration_ms=180000, album="Album"
    )
    assert (
        choose_recording(
            track,
            [
                {
                    "id": "one",
                    "title": "Domain - Live",
                    "artist-credit": [{"artist": {"name": "Credit"}}],
                }
            ],
        )
        is None
    )
    row = {
        "id": 1,
        "trackName": "Domain",
        "artistName": "Credit",
        "duration": 180,
        "albumName": "Album",
        "plainLyrics": "domain words",
    }
    assert choose_lyrics(track, [row]) == row
    assert (
        choose_lyrics(track, [row, {**row, "id": 2, "plainLyrics": "other words"}])
        is None
    )
    assert decode_reply("lrclib", 200, [], collection=True) == []


def test_compound_artist_credits_match_equivalent_connectors():
    from app.enrichment import same_recording

    track = SimpleNamespace(
        title="Domain", artists=[{"name": "First & Second"}], duration_ms=180000
    )
    assert same_recording(track, "Domain", ["First e Second"], 180000)
    assert not same_recording(track, "Domain", ["Other"], 180000)


def test_title_fallback_skips_queries_already_completed_and_still_validates_identity():
    from app.enrichment import lyrics_fallback_queries
    from app.providers import LRCLIB_QUERY_VERSION

    track = SimpleNamespace(
        title="Domain - Live",
        artists=[{"name": "Credit"}],
        duration_ms=180000,
        album="Album",
    )
    assert lyrics_fallback_queries(track, "lyrics-search-3") == [
        ("title_search", {"q": "domain live"})
    ]
    assert lyrics_fallback_queries(track, LRCLIB_QUERY_VERSION) == []
    assert len(lyrics_fallback_queries(track)) == 2
    item = {
        "id": 1,
        "trackName": "Domain - Live",
        "artistName": "Credit",
        "duration": 180,
        "albumName": "Album",
        "plainLyrics": "domain words",
    }
    assert choose_lyrics(track, [item]) == item
    for field, value in [
        ("artistName", "Other"),
        ("trackName", "Domain"),
        ("duration", None),
        ("duration", 183),
    ]:
        assert choose_lyrics(track, [{**item, field: value}]) is None
