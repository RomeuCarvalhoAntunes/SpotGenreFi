from dataclasses import replace
from types import SimpleNamespace
import re
import httpx
import pytest
from sqlalchemy import select
from fastapi.testclient import TestClient
from app.config import Settings
from app.enrichment import Enricher
from app.evidence import SourceError
from app.genius_language import lookup, lookup_genius_languages, PROVIDER
from app.language_workflow import protected_digest
from app.main import create_app
from app.models import Track, Job, Evidence, LanguageDecision

TOKEN = "test-genius-token-not-for-output"


def song(identity=123, **fields):
    return {
        "id": identity,
        "title": "Example",
        "primary_artist": {"name": "Singer"},
        "url": "https://genius.com/Singer-example-lyrics",
        **fields,
    }


def envelope(**fields):
    return {"meta": {"status": 200}, "response": fields}


def transport(enricher, handler):
    enricher.http.close()
    enricher.http = httpx.Client(transport=httpx.MockTransport(handler))
    assert enricher.gates["api.genius.com"].base_interval == 1.0
    enricher.gates["api.genius.com"].interval = 0


def track():
    return SimpleNamespace(
        uri="domain:genius",
        title="Example",
        artists=[{"name": "Singer"}],
        duration_ms=0,
        isrc="",
        album="",
        manual_language="",
    )


def test_official_api_uses_secret_header_and_only_explicit_song_language(tmp_path):
    enricher = Enricher(Settings(tmp_path, genius_access_token=TOKEN))
    seen = []

    def handler(request):
        assert request.url.host == "api.genius.com"
        assert request.headers["Authorization"] == "Bearer " + TOKEN
        assert TOKEN not in str(request.url)
        seen.append(request.url.path)
        body = (
            envelope(hits=[{"type": "song", "result": song()}])
            if request.url.path == "/search"
            else envelope(
                song=song(language="en", description={"plain": "Do not persist me"})
            )
        )
        return httpx.Response(200, json=body)

    transport(enricher, handler)
    try:
        payload, url = lookup(enricher, track())
        assert payload["language"] == "en"
        assert seen == ["/search", "/songs/123"]
        assert "description" not in payload and TOKEN not in repr(payload)
        assert url == "https://genius.com/Singer-example-lyrics"
    finally:
        enricher.http.close()


@pytest.mark.parametrize(
    "hits",
    [
        [],
        [{"type": "song", "result": song(primary_artist={"name": "Other"})}],
        [{"type": "song", "result": song(1)}, {"type": "song", "result": song(2)}],
    ],
)
def test_search_does_not_choose_wrong_artist_or_ambiguous_first_hit(tmp_path, hits):
    enricher = Enricher(Settings(tmp_path, genius_access_token=TOKEN))

    def handler(request):
        assert request.url.path == "/search"
        return httpx.Response(200, json=envelope(hits=hits))

    transport(enricher, handler)
    try:
        assert lookup(enricher, track())[0]["matched"] is False
    finally:
        enricher.http.close()


def setup_service(tmp_path, handler):
    service = create_app(Settings(tmp_path, genius_access_token=TOKEN)).state.service
    transport(service.enricher, handler)
    with service.db.session() as session:
        session.add(Job(id="genius-test", kind="classify"))
        session.add(
            Track(
                uri="domain:genius",
                title="Example",
                artists=[{"name": "Singer"}],
                genre_id="mpb",
                album_date="2001",
            )
        )
        session.add(Track(uri="domain:known", title="Known", language="pt"))
        session.add(Track(uri="spotify:local:a", title="Local", local=True))
    return service


def test_found_without_explicit_language_is_cached_but_remains_pending(tmp_path):
    calls = []

    def handler(request):
        calls.append(request.url.path)
        # Idioma de artista, descrição e título não pode substituir song.language.
        result = song(
            primary_artist={"name": "Singer", "language": "en"},
            description={"plain": "This is English"},
        )
        return httpx.Response(
            200,
            json=(
                envelope(hits=[{"type": "song", "result": result}])
                if request.url.path == "/search"
                else envelope(song=result)
            ),
        )

    service = setup_service(tmp_path, handler)
    with service.db.session() as session:
        before = protected_digest(session)
    first = lookup_genius_languages(
        service, "genius-test", ["domain:genius", "domain:known", "spotify:local:a"]
    )
    second = lookup_genius_languages(service, "genius-test", ["domain:genius"])
    assert first["matched"] == 1 and first["identified"] == 0
    assert second["cached"] == 1 and calls == ["/search", "/songs/123"]
    with service.db.session() as session:
        assert session.get(Track, "domain:genius").language == "und"
        assert protected_digest(session) == before


def test_explicit_api_language_is_candidate_and_preserves_protected_fields(tmp_path):
    def handler(request):
        return httpx.Response(
            200,
            json=(
                envelope(hits=[{"type": "song", "result": song()}])
                if request.url.path == "/search"
                else envelope(song=song(language="English"))
            ),
        )

    service = setup_service(tmp_path, handler)
    with service.db.session() as session:
        before = protected_digest(session)
    result = lookup_genius_languages(
        service, "genius-test", ["domain:genius", "domain:known", "spotify:local:a"]
    )
    assert (
        result["selected"] == 1 and result["changed"] == 0 and result["identified"] == 1
    )
    with service.db.session() as session:
        assert session.get(Track, "domain:genius").language == "und"
        assert session.get(LanguageDecision, "domain:genius").state == "pending"
        assert session.get(LanguageDecision, "domain:genius").candidates == ["en"]
        assert session.get(Track, "domain:known").language == "pt"
        assert protected_digest(session) == before


def test_invalid_token_pauses_only_genius_and_never_persists_the_token(tmp_path):
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(401, json={"meta": {"status": 401, "message": TOKEN}})

    service = setup_service(tmp_path, handler)
    with service.db.session() as session:
        session.add(
            Track(uri="domain:second", title="Example", artists=[{"name": "Singer"}])
        )
    result = lookup_genius_languages(
        service, "genius-test", ["domain:genius", "domain:second"]
    )
    assert result["state"] == "paused" and len(calls) == 1
    assert not service.cancel_event.is_set()
    with service.db.session() as session:
        assert all(
            TOKEN not in e.error + repr(e.payload)
            for e in session.scalars(select(Evidence))
        )


def test_genius_is_optional_and_settings_never_render_secret(tmp_path):
    app = create_app(Settings(tmp_path, genius_access_token=TOKEN))
    with TestClient(app) as client:
        for route in ["/settings", "/languages"]:
            response = client.get(route)
            assert response.status_code == 200
            if route == "/settings":
                assert "Genius" in response.text
            assert TOKEN not in response.text
    assert TOKEN not in repr(app.state.service.enricher.settings)
    service = create_app(Settings(tmp_path / "no-token")).state.service
    assert (
        lookup_genius_languages(service, "no-job", ["domain:unknown"])["state"]
        == "unconfigured"
    )


def test_incompatible_metadata_status_is_a_source_error():
    from app.genius_language import response_body

    with pytest.raises(SourceError) as exc:
        response_body({"meta": {"status": {}}, "response": {}})
    assert exc.value.outcome == "invalid_response"
