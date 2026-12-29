"""Indicadores do dashboard: contagens reais e denominadores explícitos."""

from urllib.parse import quote


def ring(
    key,
    title,
    value,
    total,
    detail,
    href,
    *,
    kind="progress",
    tone="green",
    unit="músicas",
    label="",
    count_label="na sua conta",
):
    known = isinstance(value, int) and isinstance(total, int) and total > 0
    percentage = round(max(0, min(100, value / total * 100)), 1) if known else None
    return {
        "id": key,
        "title": title,
        "value": value,
        "total": total,
        "percentage": percentage,
        "detail": detail,
        "href": href,
        "kind": kind,
        "tone": tone,
        "modal": True,
        "unit": unit,
        "label": label,
        "count_label": count_label,
    }


def dashboard_view(stats):
    insights = stats.get("insights", {})
    total = stats.get("unique_tracks", 0)
    spotify = insights.get("spotify_total", 0)
    local = insights.get("local_total", 0)
    identified = insights.get("spotify_languages_identified", 0)
    accepted = insights.get("spotify_catalogued", 0)
    profile = stats.get("account", {}) if stats.get("connected") else {}
    profile_url = (
        "https://open.spotify.com/user/" + quote(str(profile["id"]), safe="")
        if profile.get("id")
        else ""
    )
    extra = stats.get("dashboard_analysis", {})
    return {
        "profile_url": profile_url,
        "genre_rings": [
            ring(
                "genre-" + g["id"],
                g["name"],
                g["count"],
                stats.get("accepted", 0),
                "Subgênero" if g["subgenre"] else "Gênero principal",
                "/dashboard/details/genre?genre=" + quote(g["id"], safe=""),
            )
            for g in stats.get("genre_indicators", [])
        ],
        "rings": {
            "overview": [
                ring(
                    "catalog",
                    "Músicas únicas",
                    total,
                    total,
                    f"{spotify:,} do Spotify · {local:,} locais".replace(",", "."),
                    "/dashboard/details/catalog",
                    kind="composition",
                ),
                ring(
                    "liked",
                    "Músicas curtidas",
                    stats.get("spotify_liked"),
                    stats.get("spotify_liked"),
                    f"{stats.get('liked_imported', 0):,} no catálogo".replace(",", "."),
                    "/dashboard/details/liked",
                    kind="count",
                ),
                ring(
                    "playlists",
                    "Playlists no Spotify",
                    stats.get("spotify_playlists"),
                    stats.get("spotify_playlists"),
                    f"{stats.get('imported_playlists', 0)} importadas",
                    "/dashboard/details/playlists",
                    kind="count",
                ),
            ],
            "library": [
                ring(
                    "imported-lists",
                    "Playlists importadas",
                    stats.get("imported_playlists", 0),
                    stats.get("spotify_playlists"),
                    "Playlists do Spotify que já tiveram músicas importadas.",
                    "/dashboard/details/imported-playlists",
                    tone="blue",
                    unit="playlists",
                    label="Do Spotify para o app",
                ),
                ring(
                    "generated-playlists",
                    "Playlists de gêneros geradas",
                    stats.get("generated_genre_playlists", 0),
                    stats.get("generated_genre_playlists", 0),
                    "Criadas pelo GenreFi no Spotify a partir de regras de gênero. Rascunhos não entram.",
                    "/dashboard/details/generated-playlists",
                    kind="count",
                    unit="playlists",
                    label="Do app para o Spotify",
                    count_label="publicadas no Spotify",
                ),
                ring(
                    "shared",
                    "Em mais de uma playlist",
                    stats.get("shared_tracks", 0),
                    total,
                    "Músicas presentes em mais de uma playlist ou nas curtidas.",
                    "/dashboard/details/shared",
                    tone="blue",
                ),
                ring(
                    "duplicates",
                    "Possíveis duplicatas",
                    stats.get("possible_duplicates", 0),
                    total,
                    "Possíveis versões repetidas da mesma gravação.",
                    "/dashboard/details/duplicates",
                    tone="amber",
                ),
                ring(
                    "local",
                    "Arquivos locais",
                    local,
                    total,
                    "Ficam separados das buscas automáticas de idioma.",
                    "/dashboard/details/local",
                    tone="blue",
                ),
            ],
            "analysis": [
                ring(
                    "languages",
                    "Idiomas definidos",
                    identified,
                    spotify,
                    f"{max(0, spotify - identified)} pendentes",
                    "/dashboard/details/languages",
                ),
                ring(
                    "dated",
                    "Músicas com datas",
                    extra.get("dated", 0),
                    spotify,
                    "Data de gravação ou lançamento disponível.",
                    "/dashboard/details/dated",
                    tone="blue",
                ),
                ring(
                    "analysis-local",
                    "Arquivos locais",
                    local,
                    total,
                    "Separados das consultas automáticas aos serviços.",
                    "/dashboard/details/local",
                    tone="blue",
                ),
            ],
            "missing": [
                ring(
                    "not-classified",
                    "Músicas não catalogadas",
                    max(0, spotify - accepted),
                    spotify,
                    "Ainda sem classificação de gênero concluída.",
                    "/dashboard/details/not-classified",
                    tone="red",
                ),
                ring(
                    "language-pending",
                    "Sem idioma definido",
                    max(0, spotify - identified),
                    spotify,
                    "Idioma ainda pendente no catálogo.",
                    "/dashboard/details/language-pending",
                    tone="red",
                ),
                ring(
                    "undated",
                    "Sem datas",
                    max(0, spotify - extra.get("dated", 0)),
                    spotify,
                    "Sem data de gravação ou lançamento disponível.",
                    "/dashboard/details/undated",
                    tone="red",
                ),
                ring(
                    "without-tags",
                    "Sem tags",
                    extra.get("without_tags", 0),
                    spotify,
                    "Sem tags válidas de faixa, álbum ou artista nos serviços.",
                    "/dashboard/details/without-tags",
                    tone="red",
                ),
            ],
            "tags": [
                ring(
                    "tags-" + key,
                    title,
                    extra.get("tags", {}).get(key, 0),
                    spotify,
                    detail,
                    "/dashboard/details/tags-" + key,
                    tone=tone,
                )
                for key, title, detail, tone in (
                    (
                        "track",
                        "Tags da própria faixa",
                        "Tags vinculadas diretamente à música. Não garantem classificação concluída.",
                        "green",
                    ),
                    (
                        "album",
                        "Tags do álbum",
                        "Contexto do álbum; pode não representar o gênero da faixa.",
                        "blue",
                    ),
                    (
                        "artist",
                        "Tags do artista",
                        "Contexto do artista; não define o gênero da música.",
                        "blue",
                    ),
                )
            ],
            "services": [
                ring(
                    "service-" + item["id"],
                    item["name"],
                    item["count"],
                    spotify,
                    "Músicas com correspondência salva, sem erro.",
                    "/dashboard/details/service?provider=" + quote(item["id"], safe=""),
                    tone="blue",
                )
                for item in extra.get("services", [])
            ],
        },
        "spotify_share": round(spotify / total * 100, 1) if total else 0,
    }
