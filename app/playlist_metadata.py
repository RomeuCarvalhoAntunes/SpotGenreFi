"""Metadados de playlists e agrupamento por proprietário, sem restringir leitura."""

from app.spotify import spotify_image


def normalize_playlist(item):
    owner = item.get("owner") or {}
    container = item.get("items") or item.get("tracks") or {}
    return {
        "id": item["id"],
        "name": item.get("name", "Playlist"),
        "image": spotify_image(item.get("images")),
        "total": container.get("total") if isinstance(container, dict) else None,
        "owner_id": owner.get("id"),
        "owner_name": owner.get("display_name") or "",
        "public": item.get("public") if type(item.get("public")) is bool else None,
        "collaborative": item.get("collaborative") is True,
    }


def source_group(item, account_id):
    if item.get("id") == "liked":
        return "personal"
    owner = item.get("owner_id") or (item.get("owner") or {}).get("id")
    if not owner or not account_id:
        return "unknown"
    return "personal" if owner == account_id else "external"


def has_owner_metadata(cache):
    return cache is not None and all(
        "owner_id" in item and "public" in item for item in cache.get("items", [])
    )
