"""Tipos de atualização de idioma e leitura de sessões anteriores."""

TASK_PROVIDERS = {
    "reprocess": "lrclib",
    "search_missing": "lrclib",
    "metadata": "musicbrainz",
    "declared_language": "musixmatch",
}


def language_task(execution):
    value = execution.get("language_task", "")
    if value in TASK_PROVIDERS:
        return value
    if execution.get("language_reprocess"):
        return "reprocess"
    if execution.get("language_search_missing"):
        return "search_missing"
    return ""
