from app.config import Settings
from app.main import create_app
from app.importing import commit_snapshot
from app.models import Track


def test_album_covers_and_library_counts_render_from_the_catalog(tmp_path):
    from fastapi.testclient import TestClient

    app = create_app(Settings(tmp_path))
    uri = "spotify:track:domain"
    image = "https://i.scdn.co/image/domain-cover"
    commit_snapshot(
        app.state.db,
        [
            (
                "liked",
                "Músicas curtidas",
                {
                    "item": {"uri": uri, "name": "Domain track", "is_playable": False},
                    "_details": {
                        "uri": uri,
                        "name": "Domain track",
                        "album": {"name": "Domain album", "images": [{"url": image}]},
                    },
                },
            )
        ],
        ["liked"],
        True,
    )
    with app.state.db.session() as session:
        assert session.get(Track, uri).playable is False
    with TestClient(app) as client:
        tracks = client.get("/tracks")
        assert tracks.status_code == 200 and image in tracks.text
        source = client.get("/library/source/liked")
        assert source.status_code == 200 and image in source.text
        stats = client.get("/api/progress").json()
        assert stats["unique_tracks"] == 1
        assert stats["imported_sources"] == 1
        assert client.get("/").status_code == 200
