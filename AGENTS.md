# Orientações para agentes neste repositório

- Use `docs/spec.md` para mudanças de comportamento e `docs/architecture.md` para alterações de fluxo de dados.
- Preserve decisões confirmadas pelo usuário ao reimportar; sugestões externas e do modelo nunca substituem essas decisões.
- Mantenha leituras e gravações no Spotify separadas. Toda gravação exige uma ação explícita no painel e deve respeitar o portão de catalogação.
- Use apenas dados fictícios em testes e demonstrações. Nunca coloque `.env`, `data/`, tokens ou biblioteca real no Git.
- Execute `pytest -q` após alterar importação, rótulos, regras ou publicação. Atualize a especificação quando o comportamento mudar.
- Antes de mudar endpoints ou campos do Spotify/MusicBrainz, confira a documentação oficial atual.
