# Acompanhamento do produto

Abra o [mapa HTML](docs/roadmap.html). Ele é a fonte de verdade do progresso do Vértice Music: contém o desenho das dependências, 44 tarefas com estado, data e evidência atual, filtros e histórico de mudanças.

A cada tarefa do produto, o agente atualiza a linha correspondente no mesmo commit com `python tools/roadmap.py --task ID --status done|ready|pending|blocked --evidence "..." ` e executa `python tools/roadmap.py --check`. Os critérios de uso de cada estado estão em [AGENTS.md](AGENTS.md). Novas tarefas recebem ID e linha no HTML.

As próximas frentes são a taxonomia real e a conexão da conta, que podem avançar em paralelo. O mapa mostra quando o enriquecimento, a avaliação, as regras e a publicação ficam liberados. Nenhuma alteração real foi feita na conta Spotify até aqui.
