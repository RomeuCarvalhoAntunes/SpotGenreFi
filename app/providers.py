"""Fontes disponíveis e sua apresentação; sem credenciais ou acesso à rede."""

PROVIDER_NAMES = {
    "musicbrainz": "MusicBrainz",
    "listenbrainz": "ListenBrainz",
    "discogs": "Discogs",
    "lastfm": "Last.fm",
    "lrclib": "LRCLIB",
    "wikidata": "Wikidata",
    "wikidata_direct": "Wikidata · Spotify ID e ISRC",
    "codex_language": "Codex · pesquisa de idiomas",
    "vagalume_language": "Vagalume · letra original por scraping",
    "title_language": "Regra pessoal · idioma do título",
    "title_semantics": "ChatGPT · interpretação do título",
    "lyrics_semantic_review": "LRCLIB · revisão semântica da letra",
    "alternative_language": "Pesquisa alternativa · idioma",
    "spotify_id_language": "Idioma por Spotify ID + ISRC · índice público",
    "primary_artist_language": "Regra pessoal · cantor principal",
    "genius_language": "Genius · API de metadados de idioma",
    "genius_web": "Genius · scraping da faixa",
}
PROVIDERS = tuple(
    name
    for name in PROVIDER_NAMES
    if name
    not in {
        "wikidata",
        "wikidata_direct",
        "codex_language",
        "vagalume_language",
        "title_language",
        "title_semantics",
        "lyrics_semantic_review",
        "alternative_language",
        "spotify_id_language",
        "primary_artist_language",
        "genius_language",
    }
)
LANGUAGE_PROVIDERS = ("musicbrainz", "wikidata", "lrclib")
DEFAULT_ANALYSIS_PROVIDERS = PROVIDERS
LISTENBRAINZ_BATCH_SIZE = 1000
LISTENBRAINZ_BATCH_WAIT = 10
LRCLIB_QUERY_VERSION = "lyrics-search-4"
PROVIDER_HOSTS = {
    "musicbrainz": "musicbrainz.org",
    "listenbrainz": "api.listenbrainz.org",
    "discogs": "api.discogs.com",
    "lastfm": "ws.audioscrobbler.com",
    "lrclib": "lrclib.net",
    "wikidata": "query-next.wikidata.org",
    "wikidata_direct": "query-next.wikidata.org",
    "codex_language": "chatgpt.com",
    "vagalume_language": "www.vagalume.com.br",
    "genius_language": "api.genius.com",
    "genius_web": "genius.com",
}


def provider_labels(settings):
    return {
        **PROVIDER_NAMES,
        "lastfm": (
            "Last.fm · scraping" if settings.lastfm_mode == "web" else "Last.fm · API"
        ),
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


def analysis_workers(settings):
    """Concorrência compartilhada pela fila real e pela estimativa."""
    return {
        "musicbrainz": 1,
        "listenbrainz": 1,
        "discogs": settings.discogs_workers,
        "lastfm": 1 if settings.lastfm_mode == "web" else settings.lastfm_workers,
        "lrclib": settings.lrclib_workers,
        "genius_web": 1,
    }
