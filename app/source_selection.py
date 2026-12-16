"""Seleção explícita de origens, incluindo comandos globais da Biblioteca."""


def choose_sources(mode, chosen, available, import_job=True):
    if mode not in {"selected", "all", "playlists"}:
        raise ValueError("Modo de seleção inválido.")
    allowed = set(available) | {"liked"}
    chosen = set(chosen)
    if mode in {"all", "playlists"}:
        chosen = allowed - {"liked"} | (
            {"liked"} if mode == "all" or "liked" in chosen else set()
        )
    if (not chosen and mode == "selected") or not chosen <= allowed:
        raise ValueError(
            "Selecione as curtidas ou playlists disponíveis. Atualize a lista se necessário."
        )
    return {
        "liked": "liked" in chosen,
        "playlists": sorted(chosen - {"liked"}),
        "all_playlists": mode in {"all", "playlists"} and import_job,
    }
