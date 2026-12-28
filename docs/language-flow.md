# Fluxo de identificação de idioma

A aplicação usa um único plano em `app/language_flow.py`, compartilhado pela fila, tela de idiomas e acompanhamento da coleta. A classificação de gêneros fica para outra etapa. Resultados existentes e confirmações manuais são preservados.

## Avaliação dos mecanismos

Comparação de 500 músicas do catálogo Spotify em 28/12/2026, sem arquivos locais. A amostra foi escolhida por hash determinístico das URIs; não foi filtrada por gênero ou resultado esperado. O Genius foi consultado ao vivo, somente pela API oficial; o LRCLIB foi avaliado pelos dados já salvos, incluindo versões anteriores do detector. Portanto, a comparação mede cobertura, sem comprovar precisão nem comparar latência em condições iguais.

| Mecanismo | Dados observados | Papel no fluxo |
| --- | --- | --- |
| LRCLIB + detector local | 445/500 músicas com idioma no histórico; 4.152/4.711 no catálogo completo | Primeira consulta externa |
| Genius API | 267/500 com idioma declarado, 4 encontradas sem idioma, 118 sem candidato e 111 ambíguas; 771 requisições HTTP 200 | Localizar a obra e registrar candidato |
| Genius scraping | Disponibilidade já comprovada em páginas reais; a amostra de 500 não mediu esse coletor | Conferir texto na página identificada; guardar tags como contexto |
| Vagalume | 56 resultados históricos em 436 consultadas; na amostra de 500, quatro resultados em 41 consultadas | Alternativa de texto original para pendências |
| MusicBrainz / Wikidata | Baixa cobertura histórica de idioma; amostras diferentes, concentradas em casos difíceis | Consultas direcionadas por identidades já disponíveis |
| ChatGPT com fontes verificadas | Pesquisa e revisão já implementadas; cobertura parcial, depende da cota | Última pesquisa, após fontes diretas |
| Last.fm | Principalmente tags; na amostra, 99 dos 100 resultados de idioma dependem de regras pessoais | Contexto e regra brasileira aprovada, não confirmação pela nacionalidade |
| Idioma do cantor e título | Inferências pessoais autorizadas; não comprovam a letra daquela música | Últimas regras, identificadas como inferência; título sempre opcional |

Das 267 respostas de idioma do Genius, 253 já estavam cobertas pelo LRCLIB e 14 acrescentam candidatas. Nas 253 sobreposições houve 249 concordâncias e quatro divergências, considerando português e português brasileiro compatíveis. Não se deve consultar o Genius em toda a biblioteca quando a primeira fonte já resolveu a faixa. Não inferimos precisão dos dados sem uma referência independente.

## Ordem operacional

1. Reutilizar dados salvos e gravações idênticas verificadas.
2. Consultar LRCLIB e analisar o texto original ou a indicação explícita de instrumental.
3. Genius: localizar pela API e conferir o texto por scraping na mesma etapa. Metadado isolado fica como candidato. A análise do texto não é substituída pelo idioma declarado na página; divergência de metadado fica registrada. Duas evidências textuais conflitantes continuam pendentes para pesquisa.
4. Vagalume: procurar outra letra original.
5. MusicBrainz com identidades já salvas e Wikidata por identificadores; não iniciar descoberta ampla MusicBrainz no fluxo principal de idiomas. As ferramentas isoladas continuam disponíveis para diagnóstico.
6. Pesquisa com ChatGPT e conferência das fontes; só com a conta conectada.
7. Regra documentada do idioma habitual de canto do cantor principal.
8. Inferência pelo título, somente se marcada pelo usuário, sempre por último.

Só pendências seguem adiante. Os resultados completos, inclusive negativos, não vencem por tempo. Mudanças de identidade, falhas e versões de estratégia continuam permitindo retentativas explícitas. O limite de três falhas por música/fonte, os intervalos dos serviços e a parada independente são preservados. Letras permanecem em memória; não se carregam gravações de áudio.

## Apresentação

A tela mostra separadamente etapas encerradas e idiomas definidos. Uma execução pode concluir oito etapas e ainda terminar com pendências. A etapa atual informa seu propósito; a faixa, fonte e consulta aparecem durante a execução. Ferramentas isoladas e comparações históricas ficam recolhidas. A inferência pelo título fica no fluxo de idiomas, fora da coleta geral. Retomar usa a seleção anterior ainda pendente, sem refazer as fontes concluídas.
