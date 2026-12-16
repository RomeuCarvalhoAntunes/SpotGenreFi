"""Fontes disponíveis e sua apresentação; sem credenciais ou acesso à rede."""

PROVIDER_NAMES = {
    "musicbrainz": "MusicBrainz",
    "listenbrainz": "ListenBrainz",
    "discogs": "Discogs",
    "lastfm": "Last.fm",
    "lrclib": "LRCLIB",
}
PROVIDERS = tuple(PROVIDER_NAMES)
LISTENBRAINZ_BATCH_SIZE = 12
PROVIDER_HOSTS = {
    "musicbrainz": "musicbrainz.org",
    "listenbrainz": "api.listenbrainz.org",
    "discogs": "api.discogs.com",
    "lastfm": "ws.audioscrobbler.com",
    "lrclib": "lrclib.net",
}


def resolve_providers(providers=None):
    """ListenBrainz precisa da identidade da gravação verificada no MusicBrainz."""
    selected = set(PROVIDERS if providers is None else providers)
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
