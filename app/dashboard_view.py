"""Indicadores do dashboard: contagens reais e denominadores explícitos."""

from urllib.parse import quote


def ring(key, title, value, total, detail, href, *, kind="progress", tone="green"):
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
    return {
        "profile_url": profile_url,
        "rings": {
            "overview": [
                ring(
                    "catalog",
                    "Músicas únicas",
                    total,
                    total,
                    f"{spotify:,} do Spotify · {local:,} locais".replace(",", "."),
                    "/tracks",
                    kind="composition",
                ),
                ring(
                    "liked",
                    "Músicas curtidas",
                    stats.get("spotify_liked"),
                    stats.get("spotify_liked"),
                    f"{stats.get('liked_imported', 0):,} no catálogo".replace(",", "."),
                    "/library/source/liked",
                    kind="count",
                ),
                ring(
                    "playlists",
                    "Playlists no Spotify",
                    stats.get("spotify_playlists"),
                    stats.get("spotify_playlists"),
                    f"{stats.get('imported_playlists', 0)} importadas",
                    "/library",
                    kind="count",
                ),
            ],
            "library": [
                ring(
                    "shared",
                    "Em mais de uma lista",
                    stats.get("shared_tracks", 0),
                    total,
                    "Músicas presentes em mais de uma playlist ou nas curtidas.",
                    "/library",
                    tone="blue",
                ),
                ring(
                    "duplicates",
                    "Possíveis duplicatas",
                    stats.get("possible_duplicates", 0),
                    total,
                    "Possíveis versões repetidas da mesma gravação.",
                    "/enrichment",
                    tone="amber",
                ),
                ring(
                    "local",
                    "Arquivos locais",
                    local,
                    total,
                    "Ficam separados das buscas automáticas de idioma.",
                    "/tracks",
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
                    "/languages",
                ),
                ring(
                    "classified",
                    "Músicas catalogadas",
                    accepted,
                    spotify,
                    f"{max(0, spotify - accepted):,} aguardando classificação".replace(
                        ",", "."
                    ),
                    "/analysis/classification",
                ),
            ],
        },
        "spotify_share": round(spotify / total * 100, 1) if total else 0,
    }
