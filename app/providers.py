"""Fontes disponíveis e sua apresentação; sem credenciais ou acesso à rede."""

PROVIDER_NAMES = {
    "musicbrainz": "MusicBrainz",
    "listenbrainz": "ListenBrainz",
    "discogs": "Discogs",
    "lastfm": "Last.fm",
    "lrclib": "LRCLIB",
    "musixmatch": "Musixmatch",
}
PROVIDERS = tuple(PROVIDER_NAMES)
DEFAULT_PROVIDERS = tuple(name for name in PROVIDERS if name != "musixmatch")
LISTENBRAINZ_BATCH_SIZE = 1000
LISTENBRAINZ_BATCH_WAIT = 10
LRCLIB_QUERY_VERSION = "lyrics-search-4"
PROVIDER_HOSTS = {
    "musicbrainz": "musicbrainz.org",
    "listenbrainz": "api.listenbrainz.org",
    "discogs": "api.discogs.com",
    "lastfm": "ws.audioscrobbler.com",
    "lrclib": "lrclib.net",
    "musixmatch": "api.musixmatch.com",
}


def provider_labels(settings):
    return {
        **PROVIDER_NAMES,
        "lastfm": "Last.fm · scraping"
        if settings.lastfm_mode == "web"
        else "Last.fm · API",
    }


def context_tags(payload):
    if payload.get("scope") not in {"release", "artist"}:
        return []
    return [
        tag
        for key in ("album_tags", "artist_tags")
        for tag in payload.get(key, [])
        if isinstance(tag, str) and tag.strip()
    ]


def resolve_providers(providers=None):
    """ListenBrainz precisa da identidade da gravação verificada no MusicBrainz."""
    selected = set(DEFAULT_PROVIDERS if providers is None else providers)
    if not selected or not selected <= set(PROVIDERS):
        raise ValueError("Selecione ao menos uma fonte de análise válida.")
    if "listenbrainz" in selected:
        selected.add("musicbrainz")
    return tuple(name for name in PROVIDERS if name in selected)


def recording_tags(payload):
    """Estilos de artistas ou lançamentos nunca viram evidência da gravação."""
    if payload.get("scope", "recording") != "recording":
        return []
    return [
        tag for tag in payload.get("tags", []) if isinstance(tag, str) and tag.strip()
    ]
