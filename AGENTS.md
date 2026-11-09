# Orientações para agentes neste repositório

- Use `docs/spec.md` para mudanças de comportamento e `docs/architecture.md` para alterações de fluxo de dados.
- Preserve decisões confirmadas pelo usuário ao reimportar; sugestões externas e do modelo nunca substituem essas decisões.
- Mantenha leituras e gravações no Spotify separadas. Toda gravação exige uma ação explícita no painel e deve respeitar o portão de catalogação.
- Use apenas dados fictícios em testes e demonstrações. Nunca coloque `.env`, `data/`, tokens ou biblioteca real no Git.
- Execute `pytest -q` após alterar importação, rótulos, regras ou publicação. Atualize a especificação quando o comportamento mudar.
- Antes de mudar endpoints ou campos do Spotify/MusicBrainz, confira a documentação oficial atual.
- `docs/roadmap.html` é o registro de progresso do produto. Em cada tarefa que altere ou avance o produto, atualize o ID correspondente antes de encerrar o trabalho, mesmo que o estado continue pendente; registre data e evidência do avanço com `python tools/roadmap.py --task ID --status done|ready|pending|blocked --evidence "..." `. Inclua a atualização no mesmo commit das mudanças. Use `done` apenas quando o critério de conclusão da linha tiver sido verificado; `ready` indica implementação ainda dependente de validação real. Se surgir uma tarefa sem ID, adicione uma linha nova ao HTML antes de encerrá-la. Não inclua dados privados na evidência.
- Após cada atualização do mapa, execute `python tools/roadmap.py --check` e confira o HTML. O histórico de mudanças é acrescentado pelo script; preserve-o.
