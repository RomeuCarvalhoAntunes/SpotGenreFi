"""Navegação do fluxo; as rotas anteriores continuam disponíveis."""

from app.step_guides import STAGE_GUIDES

MAIN_LINKS = (
    ("overview", "/", "Visão geral", "overview"),
    ("analysis", "/analysis", "Análise", "waveform"),
    ("playlists", "/playlists", "Playlists", "playlist"),
    ("settings", "/settings", "Configurações", "settings"),
    ("components", "/components", "Componentes · temporário", "components"),
)
ANALYSIS_STEPS = (
    ("library", "/library", "Biblioteca"),
    ("automatic", "/analysis", "Coleta"),
    ("languages", "/languages", "Idiomas"),
    ("calibration", "/calibration", "Calibração"),
    ("classification", "/analysis/classification", "Classificação"),
    ("review", "/analysis/review", "Revisão"),
)
ANALYSIS_TOOLS = (
    ("data", "/enrichment", "Dados das músicas"),
    ("tags", "/tag-mappings", "Tags do Last.fm"),
    ("confirmations", "/analysis/confirmations", "Confirmações"),
)
PLAYLIST_TABS = (
    ("playlists", "/playlists", "Minhas playlists"),
    ("genres", "/genres", "Gêneros"),
    ("cleanup", "/cleanup", "Limpar curtidas"),
)


def within(path, prefix):
    return path == prefix or path.startswith(prefix + "/")


def navigation(path, *, preview_kind=None):
    if within(path, "/components"):
        section, active = "components", ""
    elif within(path, "/settings") or within(path, "/auth"):
        section, active = "settings", ""
    elif any(
        within(path, prefix)
        for prefix in ("/playlists", "/genres", "/proposals", "/cleanup", "/preview")
    ):
        section = "playlists"
        active = (
            "genres"
            if any(within(path, p) for p in ("/genres", "/proposals"))
            else (
                "cleanup"
                if within(path, "/cleanup") or preview_kind == "cleanup"
                else "playlists"
            )
        )
    elif path == "/":
        section, active = "overview", ""
    else:
        section, active = "analysis", "automatic"
        for prefix, key in (
            ("/library", "library"),
            ("/enrichment", "data"),
            ("/languages", "languages"),
            ("/calibration", "calibration"),
            ("/tag-mappings", "tags"),
            ("/review/portuguese", "confirmations"),
            ("/analysis/classification", "classification"),
            ("/analysis/confirmations", "confirmations"),
            ("/analysis/review", "review"),
            ("/tracks", "classification"),
            ("/track", "review"),
        ):
            if within(path, prefix):
                active = key
                break
    return {
        "main_navigation": MAIN_LINKS,
        "navigation_section": section,
        "workspace": (
            {
                "label": "Análise" if section == "analysis" else "Playlists",
                "active": active,
                "guide": STAGE_GUIDES.get(active),
                "step": {
                    "data": "automatic",
                    "tags": "automatic",
                    "confirmations": "review",
                }.get(active, active),
                "tool_label": next(
                    (label for key, _, label in ANALYSIS_TOOLS if key == active), None
                ),
                "tabs": ANALYSIS_STEPS if section == "analysis" else PLAYLIST_TABS,
                "tools": ANALYSIS_TOOLS if section == "analysis" else (),
            }
            if section in {"analysis", "playlists"}
            else None
        ),
    }
