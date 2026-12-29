"""Dados públicos do perfil devolvidos pelo Spotify, sem credenciais."""

from datetime import datetime
from urllib.parse import quote, urlsplit
from zoneinfo import ZoneInfo

from app.spotify import spotify_image


def profile_image(images):
    image = spotify_image(images)
    if image:
        return image
    for entry in images if isinstance(images, list) else []:
        url = entry.get("url") if isinstance(entry, dict) else None
        if not isinstance(url, str):
            continue
        try:
            p = urlsplit(url)
            if (
                p.scheme == "https"
                and not p.username
                and not p.password
                and p.port in {None, 443}
                and (p.hostname or "").endswith(".fbcdn.net")
            ):
                return url
        except ValueError:
            continue
    return ""


def profile_data(profile, previous=None):
    previous = previous or {}
    identity = profile["id"]
    return {
        **previous,
        "id": identity,
        "account_id": profile.get("account_id", previous.get("account_id")),
        "name": profile.get("display_name") or identity,
        "image": (
            profile_image(profile.get("images"))
            if "images" in profile
            else profile_image([{"url": previous.get("image", "")}])
        ),
        "url": "https://open.spotify.com/user/" + quote(str(identity), safe=""),
        "product": profile.get("product", previous.get("product")),
        "updated_at": datetime.now(ZoneInfo("America/Sao_Paulo")).strftime(
            "%d/%m/%Y %H:%M"
        ),
    }
