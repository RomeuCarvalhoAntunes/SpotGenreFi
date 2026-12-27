"""Tipos de atualização de idioma e leitura de sessões anteriores."""

TASK_PROVIDERS = {
    "search": "musicbrainz",
    "complete": "musicbrainz",
    "direct": "wikidata_direct",
    "llm": "codex_language",
    "rescue": "codex_language",
    "web": "vagalume_language",
    "reprocess": "lrclib",
    "search_missing": "lrclib",
    "metadata": "musicbrainz",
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
