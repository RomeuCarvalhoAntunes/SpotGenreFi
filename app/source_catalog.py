"""Serviços do fluxo e tempos observados no histórico local, sem novas consultas."""

from statistics import median
from sqlalchemy import select
from app.models import SourceAttempt

SOURCES = (
    (
        "spotify",
        "Spotify",
        "Importação",
        "Playlists, curtidas e metadados das músicas.",
    ),
    (
        "lrclib",
        "LRCLIB",
        "Principal",
        "Letra para identificar idioma e indicação de instrumental.",
    ),
    (
        "lastfm",
        "Last.fm · scraping",
        "Principal",
        "Tags da música; álbum e artista entram como contexto.",
    ),
    (
        "musicbrainz",
        "MusicBrainz",
        "Principal",
        "Identidade da gravação, datas e metadados.",
    ),
    (
        "genius_language",
        "Genius · API",
        "Idioma",
        "Localiza a música; o idioma informado ainda precisa ser conferido.",
    ),
    (
        "genius_web",
        "Genius · scraping",
        "Complemento",
        "Confere o idioma pelo texto e obtém tags.",
    ),
    (
        "listenbrainz",
        "ListenBrainz",
        "Complemento",
        "Dados vinculados à gravação; depende do MusicBrainz.",
    ),
    ("discogs", "Discogs", "Complemento", "Informações do lançamento e tags do álbum."),
    (
        "vagalume_language",
        "Vagalume · scraping",
        "Alternativa de idioma",
        "Busca texto para identificar idiomas ainda pendentes.",
    ),
    (
        "wikidata",
        "Wikidata",
        "Alternativa de idioma",
        "Metadados vinculados por identificadores.",
    ),
    (
        "codex_language",
        "ChatGPT",
        "Últimos casos",
        "Pesquisa e confere fontes para os idiomas restantes.",
    ),
    (
        "spotify_id_language",
        "Índice público por Spotify ID",
        "Resgate opcional",
        "Alternativa antiga de identificação, fora do fluxo automático principal.",
    ),
)


def source_catalog(session):
    rows = []
    for key, name, stage, description in SOURCES:
        providers = [key, "wikidata_direct"] if key == "wikidata" else [key]
        times = list(
            session.scalars(
                select(SourceAttempt.duration_ms)
                .where(
                    SourceAttempt.provider.in_(providers),
                    SourceAttempt.outcome == "matched",
                    SourceAttempt.duration_ms > 0,
                    SourceAttempt.request_count > 0,
                )
                .order_by(SourceAttempt.id.desc())
                .limit(200)
            )
        )
        seconds = round(median(times) / 1000, 2) if times else None
        rows.append(
            dict(
                id=key,
                name=name,
                stage=stage,
                description=description,
                seconds=seconds,
                samples=len(times),
                pace=(
                    "Sem histórico"
                    if seconds is None
                    else (
                        "Poucos registros"
                        if len(times) < 10
                        else (
                            "Mais rápido"
                            if seconds <= 3
                            else "Intermediário" if seconds <= 10 else "Mais demorado"
                        )
                    )
                ),
            )
        )
    return rows
