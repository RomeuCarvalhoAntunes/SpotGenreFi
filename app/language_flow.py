"""Plano e apresentação únicos da busca; não consulta serviços nem altera dados."""

STAGE_DEFINITIONS = (
    (
        "saved",
        "Dados salvos",
        "Reutiliza idiomas e evidências já conferidos, sem novas consultas.",
    ),
    (
        "lrclib",
        "LRCLIB",
        "Procura a letra original e identifica seu idioma. Instrumental exige indicação explícita.",
    ),
    (
        "genius",
        "Genius · localizar e conferir",
        "A API localiza a música e sugere um idioma; o texto da página é conferido por scraping. Metadado isolado não confirma o idioma.",
    ),
    (
        "web",
        "Vagalume",
        "Procura outra letra original apenas para as músicas ainda pendentes.",
    ),
    (
        "metadata",
        "Metadados vinculados",
        "Consulta MusicBrainz com identidades já conhecidas e Wikidata por identificadores. Não inicia uma nova varredura de artistas.",
    ),
    (
        "research",
        "Pesquisa com ChatGPT",
        "Pesquisa e confere fontes dos casos restantes. Requer a conta conectada e usa sua cota.",
    ),
    (
        "artist",
        "Cantor principal · regra pessoal",
        "Aplica somente perfis documentados de idioma habitual de canto; não é confirmação pela letra.",
    ),
    (
        "title",
        "Título · opção final",
        "Só aplica a inferência pelo texto do título se você marcou essa opção. Sempre fica identificada como regra pessoal.",
    ),
)
STAGES = tuple(
    (key, f"{i} · {title}") for i, (key, title, _) in enumerate(STAGE_DEFINITIONS, 1)
)
STATE_LABELS = {
    "waiting": "A seguir",
    "running": "Em andamento",
    "done": "Concluída",
    "skipped": "Sem pendências",
    "disabled": "Não selecionada",
    "unconfigured": "Não configurada",
    "paused": "Pausada",
    "interrupted": "Interrompida",
    "error": "Com falha",
}


def language_flow(execution, *, busy=False, job=None):
    saved = {stage["key"]: stage for stage in execution.get("language_stages", [])}
    active = execution.get("language_task") == "search" and bool(saved)
    stages = []
    for key, title, description in STAGE_DEFINITIONS:
        stage = {
            "key": key,
            "title": title,
            "description": description,
            "state": "waiting",
            "changed": 0,
            **saved.get(key, {}),
        }
        if not busy and stage["state"] == "running":
            stage["state"] = "interrupted"
        stage["state_label"] = STATE_LABELS.get(stage["state"], stage["state"])
        stages.append(stage)
    summary = execution.get("language_search", {})
    completed = sum(
        s["state"] not in {"waiting", "running", "interrupted"} for s in stages
    )
    current = next(
        (s for s in stages if s["state"] in {"running", "interrupted"}), None
    )
    selected = summary.get("selected", 0)
    pending = summary.get("pending", selected)
    resolved = max(0, selected - pending)
    return {
        "visible": active,
        "stages": stages,
        "current": current,
        "selected": selected,
        "pending": pending,
        "resolved": resolved,
        "completed": completed,
        "total_stages": len(stages),
        "finished": bool(summary.get("finished")),
        "busy": bool(busy and active),
        "active": list(execution.get("active", {}).values()) if busy and active else [],
        "headline": f"{resolved} idiomas definidos · {pending} pendentes nesta seleção",
        "progress_label": f"{completed} de {len(stages)} etapas encerradas",
        "result": (
            (
                "Busca encerrada; ainda há músicas sem evidência suficiente."
                if pending
                else "Todos os idiomas desta seleção foram definidos."
            )
            if summary.get("finished")
            else "Somente as pendências avançam. Resultados concluídos ficam salvos."
        ),
    }
