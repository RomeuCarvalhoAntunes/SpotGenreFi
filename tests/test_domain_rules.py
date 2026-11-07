import json

from app.domain import memberships
from app.rules import matches, select_tracks, validate_rule


def track(uri, date, primary="sertanejo", secondaries=(), subgenres=(), region="brasileira"):
    return {"spotify_uri": uri, "primary_genre": primary,
            "secondary_genres_json": json.dumps(secondaries), "subgenres_json": json.dumps(subgenres),
            "region": region, "language": "pt", "version_type": "original", "liked_at": None,
            "artist": "Artista", "release_date_override": None, "mb_release_date": date,
            "album_release_date": None}


def test_hybrid_only_inherits_dominant_parent():
    genres = {"funknejo": {"kind": "subgenre", "dominant_parent": "sertanejo"},
              "sertanejo": {"kind": "primary"}, "funk": {"kind": "primary"}}
    song = track("spotify:track:1", "2024", subgenres=["funknejo"])
    assert memberships(song, genres) == {"sertanejo", "funknejo"}
    song["secondary_genres_json"] = json.dumps(["funk"])
    assert memberships(song, genres) == {"sertanejo", "funknejo", "funk"}


def test_nested_rules_and_release_order():
    genres = {"sertanejo": {"kind": "primary"}, "funk": {"kind": "primary"}}
    rule = {"op": "or", "children": [
        {"op": "and", "children": [{"field": "genre", "operator": "eq", "value": "sertanejo"},
                                    {"field": "region", "operator": "eq", "value": "brasileira"}]},
        {"field": "genre", "operator": "eq", "value": "funk"}]}
    songs = [track("spotify:track:old", "2020"), track("spotify:track:new", "2025-02"),
             track("spotify:track:missing", None, primary="funk"),
             track("spotify:track:excluded", "2026", region="internacional")]
    selected = select_tracks(rule, songs, genres)
    assert [s["spotify_uri"] for s in selected] == ["spotify:track:new", "spotify:track:old", "spotify:track:missing"]


def test_invalid_rule_rejected():
    try:
        validate_rule({"field": "__class__", "operator": "eq", "value": "x"})
    except ValueError:
        pass
    else:
        raise AssertionError("Unknown rule field should fail")
