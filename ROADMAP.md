# Mapa de trabalho

Este arquivo acompanha o produto. O mapa visual, com tarefas individuais, responsáveis, dependências e evidências de conclusão, está em `../vertice-ai-lab/roadmap.html` no repositório irmão. A implementação local inicial está pronta; os marcos com sua conta e sua taxonomia dependem de dados que só você pode fornecer no painel.

| Marco | Estado | Entrega e aceite | Pode avançar em paralelo |
| --- | --- | --- | --- |
| 1. Fundamentos | Implementado | Dois repositórios, especificação, arquitetura, guia de leitura e comandos de execução | — |
| 2. Taxonomia | Ferramenta pronta; conteúdo pendente | Cadastrar sua lista real, híbridos e exemplos confirmados | 3 |
| 3. Integração | Implementado com testes simulados; validação real pendente | Conectar Premium, importar curtidas e playlists próprias/colaborativas, verificar contagens | 2 |
| 4. Enriquecimento | Implementado; cobertura real pendente | Conferir correspondências, idiomas e datas; corrigir casos ambíguos | 5 após amostra importada |
| 5. Classificador | Implementado com teste local; calibração real pendente | Treinar com seus rótulos e revisar precisão por gênero | 6 |
| 6. Regras | Implementado com testes; regras reais pendentes | Criar playlist por cada gênero atribuído, revisar prévia e ordem | 5 |
| 7. Publicação | Implementado com testes simulados; operação real pendente | Catalogação completa → playlists privadas → verificação → 50 curtidas → regeneração → público | 5 e 6 |
| 8. Portfólio | Estrutura e demo fictícia prontas; resultados reais pendentes | Capturas anonimizadas, métricas reais e relato das decisões | Evolui ao longo dos demais |

## Primeiro ciclo recomendado

1. Leia `../vertice-ai-lab/index.html` e consulte o mapa visual. O material explica as decisões; não há exercícios.
2. Configure `.env`, execute o app e cadastre 3–5 gêneros principais e seus híbridos.
3. Conecte Spotify e importe a biblioteca. Confira contagens e as playlists sem acesso.
4. Classifique manualmente uma amostra variada antes de treinar. Revise qualquer erro de data, versão ou idioma.
5. Crie as primeiras regras e confronte prévias com músicas que você conhece bem. Só depois avance para a biblioteca completa.
