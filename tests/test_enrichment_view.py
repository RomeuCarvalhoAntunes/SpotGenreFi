"""Inspeção e exportação com SQLite real; sem respostas remotas simuladas."""

import csv
from datetime import datetime, timedelta, timezone
from io import StringIO

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.config import Settings
from app.db import revision
from app.enrichment_view import (
    COLUMNS,
    build_row,
    public_link,
    source_matches,
    timestamp,
)
from app.main import create_app
from app.models import CatalogDecision, Evidence, Genre, Origin, SourceAttempt, Track

MBID = "00000000-0000-0000-0000-000000000001"


def seed(app):
    db = app.state.db
    old = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat()
    with db.session() as session:
        session.add_all(
            [
                Track(
                    uri="domain:complete",
                    title="Domain A",
                    artists=[{"id": "credit-id", "name": "Credit"}],
                    album="Domain album",
                    album_id="album-id",
                    album_date="2020",
                    duration_ms=180000,
                    isrc="BRABC2000001",
                    language="en",
                ),
                Track(
                    uri="domain:context",
                    title="=1+1",
                    artists=[{"name": "Credit"}],
                    language="pt",
                    album="Context album",
                ),
                Track(uri="domain:empty", title="Domain empty"),
                Track(uri="domain:legacy", title="Domain legacy", language="en"),
            ]
        )
        session.flush()
        session.add_all(
            [
                Evidence(
                    track_uri="domain:complete",
                    provider="lastfm",
                    url="https://www.last.fm/music/Credit/_/Domain?api_key=private-token",
                    payload={
                        "matched": True,
                        "scope": "recording",
                        "tags": ["metal"],
                        "method": "public_page",
                        "api_key": "secret-payload",
                    },
                ),
                Evidence(
                    track_uri="domain:complete",
                    provider="musicbrainz",
                    payload={
                        "matched": True,
                        "scope": "recording",
                        "tags": ["rock"],
                        "recording_id": MBID,
                        "recording_date": "2001",
                    },
                ),
                Evidence(
                    track_uri="domain:complete",
                    provider="listenbrainz",
                    payload={"matched": False, "dependency_missing": True},
                ),
                Evidence(
                    track_uri="domain:complete",
                    provider="lrclib",
                    payload={
                        "matched": True,
                        "record_id": 123,
                        "language": "en",
                        "languages": {"en": 100},
                        "dominant_share": 1.0,
                        "plainLyrics": "private-lyrics",
                    },
                ),
                Evidence(
                    track_uri="domain:complete",
                    provider="discogs",
                    fetched_at=old,
                    payload={
                        "matched": True,
                        "scope": "release",
                        "release_id": 456,
                        "release_title": "Expired release title",
                        "album_tags": ["Expired genre"],
                        "source_fetched_at": old,
                        "_album": "Previous album",
                    },
                ),
                Evidence(
                    track_uri="domain:complete",
                    provider="spotify-album",
                    payload={
                        "matched": True,
                        "album": "Domain album",
                        "image": "https://i.scdn.co/image/domain",
                    },
                ),
                Evidence(
                    track_uri="domain:context",
                    provider="lastfm",
                    payload={
                        "matched": True,
                        "scope": "artist",
                        "artist_tags": ["rock"],
                    },
                ),
                Evidence(
                    track_uri="domain:context",
                    provider="lrclib",
                    payload={
                        "matched": False,
                        "reason": "Letra ausente ou identidade incerta.",
                    },
                ),
                Evidence(
                    track_uri="domain:legacy",
                    provider="lastfm",
                    payload={"matched": True, "tags": ["rock"]},
                ),
                SourceAttempt(
                    track_uri="domain:complete",
                    provider="lastfm",
                    outcome="unavailable",
                    http_status=503,
                    request_count=3,
                    duration_ms=200,
                    message="secret-attempt",
                ),
                Origin(
                    track_uri="domain:complete",
                    source_id="liked",
                    source_name="Músicas curtidas",
                ),
            ]
        )
    app.state.service.classify_cached({"uris": ["domain:complete"]}, seal=True)


def row_for(app, uri):
    with app.state.db.session() as session:
        return build_row(
            session.get(Track, uri),
            list(session.scalars(select(Evidence).where(Evidence.track_uri == uri))),
            list(
                session.scalars(
                    select(SourceAttempt).where(SourceAttempt.track_uri == uri)
                )
            ),
            {g.id: g for g in session.scalars(select(Genre))},
            revision(session)["taxonomy"],
            session.get(CatalogDecision, uri),
            as_of=datetime.now(timezone.utc),
            detailed=True,
        )


def test_preserved_data_and_failed_attempt_are_distinct_and_stale_content_is_hidden(
    tmp_path,
):
    app = create_app(Settings(tmp_path))
    seed(app)
    row = row_for(app, "domain:complete")
    lastfm = row["sources"]["lastfm"]
    assert lastfm["state"] == "matched" and lastfm["failed"]
    assert source_matches(lastfm, "matched") and source_matches(lastfm, "error")
    assert row["cells"]["lastfm_tags"]["value"] == "metal"
    assert "última consulta falhou" in row["cells"]["lastfm_status"]["value"]
    assert row["sources"]["discogs"]["state"] == "expired"
    assert (
        row["cells"]["album_tags"]["value"]
        == row["cells"]["discogs_id"]["value"]
        == "—"
    )
    assert "Expired genre" not in str(row["sources"]["discogs"]["fields"])
    assert row["sources"]["listenbrainz"]["state"] == "dependency"
    assert row["cells"]["release_date"]["value"] == "2001"
    assert row["cells"]["album_date"]["value"] == "2020"
    assert row["cells"]["genre"]["origin"] == "Decisão fixada"
    assert not row["missing"]["metadata"] and not row["missing"]["lastfm_tags"]
    assert row["matched_count"] == 3
    assert len(row["cells"]) == len(COLUMNS)


def test_unknown_scopes_and_context_are_not_presented_as_direct_tags(tmp_path):
    app = create_app(Settings(tmp_path))
    seed(app)
    for uri in ("domain:context", "domain:legacy"):
        row = row_for(app, uri)
        assert row["missing"]["lastfm_tags"]
        assert row["cells"]["lastfm_tags"]["value"] == "—"
        assert not source_matches(row["sources"]["lastfm"], "recording")
    assert (
        row_for(app, "domain:context")["cells"]["artist_tags"]["value"]
        == "Last.fm: rock"
    )
    empty = row_for(app, "domain:empty")
    assert all(source["state"] == "unqueried" for source in empty["sources"].values())
    assert empty["missing"]["language"] and empty["missing"]["genre"]


def test_overview_filters_details_and_csv_are_read_only_during_collection(tmp_path):
    app = create_app(Settings(tmp_path))
    seed(app)
    db = app.state.db
    service = app.state.service
    with db.session() as session:
        before = revision(session)
        decision_hash = session.get(CatalogDecision, "domain:complete").input_hash
        attempt_count = session.scalar(select(func.count()).select_from(SourceAttempt))
    service.work_lock.acquire()
    service.running_kind = "classify"
    try:
        with TestClient(app) as client:
            page = client.get("/enrichment")
            assert page.status_code == 200 and "Dados das músicas" in page.text
            for params in (
                {"provider": "lastfm", "result": "error"},
                {"provider": "lastfm", "result": "recording"},
                {"q": "BRABC2000001"},
                {"source": "liked"},
            ):
                response = client.get("/enrichment", params=params)
                assert (
                    response.status_code == 200
                    and response.text.count('class="track-with-cover"') == 1
                )
            assert (
                client.get(
                    "/enrichment", params={"provider": "lrclib", "result": "no_match"}
                ).text.count('class="track-with-cover"')
                == 1
            )
            assert (
                client.get("/enrichment", params={"missing": "isrc"}).text.count(
                    'class="track-with-cover"'
                )
                == 3
            )
            detail = client.get(
                "/enrichment/details", params={"uri": "domain:complete"}
            )
            assert (
                detail.status_code == 200 and "Scraping · página pública" in detail.text
            )
            for private in (
                "secret-payload",
                "private-token",
                "private-lyrics",
                "secret-attempt",
                "Expired genre",
                "Expired release title",
            ):
                assert private not in detail.text
            assert client.get("/enrichment/details?uri=missing").status_code == 400
            for params in (
                {"provider": "invalid"},
                {"missing": "invalid"},
                {"result": "invalid"},
            ):
                assert client.get("/enrichment", params=params).status_code == 400
            export = client.get("/enrichment/export.csv")
            assert (
                export.status_code == 200
                and "genrefi-dados-enriquecidos.csv"
                in export.headers["content-disposition"]
            )
            data = list(
                csv.DictReader(StringIO(export.text.lstrip("\ufeff")), delimiter=";")
            )
            assert len(data) == 4 and len(data[0]) == len(COLUMNS)
            assert (
                next(item for item in data if item["URI Spotify"] == "domain:context")[
                    "Música"
                ]
                == "'=1+1"
            )
            assert (
                len(
                    list(
                        csv.DictReader(
                            StringIO(
                                client.get(
                                    "/enrichment/export.csv?q=BRABC2000001"
                                ).text.lstrip("\ufeff")
                            ),
                            delimiter=";",
                        )
                    )
                )
                == 1
            )
        with db.session() as session:
            assert revision(session) == before
            assert (
                session.get(CatalogDecision, "domain:complete").input_hash
                == decision_hash
            )
            assert (
                session.scalar(select(func.count()).select_from(SourceAttempt))
                == attempt_count
            )
    finally:
        service.running_kind = None
        service.work_lock.release()


def test_pagination_and_empty_account(tmp_path):
    app = create_app(Settings(tmp_path))
    with TestClient(app) as client:
        assert "Nenhuma música nesta seleção" in client.get("/enrichment").text
    with app.state.db.session() as session:
        session.add_all(
            Track(uri=f"domain:{index}", title=f"Domain {index:03}")
            for index in range(53)
        )
    with TestClient(app) as client:
        assert client.get("/enrichment").text.count('class="track-with-cover"') == 50
        assert (
            client.get("/enrichment?page=2").text.count('class="track-with-cover"') == 3
        )
        exported = list(
            csv.DictReader(
                StringIO(client.get("/enrichment/export.csv").text.lstrip("\ufeff")),
                delimiter=";",
            )
        )
        assert len(exported) == 53


def test_divergences_and_local_time(tmp_path):
    app = create_app(Settings(tmp_path))
    seed(app)
    with app.state.db.session() as session:
        session.add(
            Evidence(
                track_uri="domain:complete",
                provider="editorial",
                payload={"matched": True, "language": "pt-BR"},
            )
        )
        item = session.scalar(
            select(Evidence).where(
                Evidence.provider == "listenbrainz",
                Evidence.track_uri == "domain:complete",
            )
        )
        item.payload = {
            "matched": True,
            "scope": "recording",
            "language": "es",
            "recording_id": "00000000-0000-0000-0000-000000000002",
            "recording_date": "2002",
        }
    row = row_for(app, "domain:complete")
    assert "Idiomas diferentes entre fontes" in row["conflicts"]
    assert "Datas externas divergentes" in row["conflicts"]
    assert "IDs de gravação divergentes" in row["conflicts"]
    assert timestamp("2026-12-17T15:30:00+00:00") == "17/12/2026 12:30"
    assert (
        public_link("https://service.example/path?api_key=secret#token")
        == "https://service.example/path"
    )
    assert public_link("https://user:password@service.example/path") == ""


def test_matching_external_language_does_not_hide_manual_confirmation(tmp_path):
    app = create_app(Settings(tmp_path))
    seed(app)
    with app.state.db.session() as session:
        track = session.get(Track, "domain:complete")
        track.status = "confirmed"
    row = row_for(app, "domain:complete")
    assert row["values"]["language_origin"] == "Confirmado por você"
    assert row["cells"]["language"]["origin"] == "Confirmado por você"
