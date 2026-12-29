# Arquitetura

```mermaid
flowchart LR
    S[Spotify] --> I[Importação paginada]
    I --> D[(SQLite local)]
    M[MusicBrainz] --> E[Evidências por gravação]
    L[Last.fm] --> E
    R[LRCLIB] --> G[Idioma local]
    G --> E
    E --> D
    D --> C[Regras de classificação]
    C --> U[Painel de revisão]
    U --> D
    D --> P[Motor de playlists]
    P --> V[Prévia versionada]
    V --> A[Confirmação do usuário]
    A --> S
```

## Responsabilidades

| Módulo | Responsabilidade |
|---|---|
| `config.py` | Configurações e diretórios locais |
| `__main__.py` e `launcher.py` | Inicialização local, processo em segundo plano, identidade da instância, PID e log |
| `setup.py` | Conferência local dos requisitos de importação e do retorno OAuth |
| `models.py` e `db.py` | Persistência, transações, revisões e backups |
| `taxonomy.py` | Perfis iniciais aprovados |
| `domain.py` | Elegibilidade, hierarquia, filtros e ordenação |
| `catalog.py` | Consulta compartilhada pelos filtros da tela e pela exportação CSV de revisão |
| `enrichment_view.py` e `routes_enrichment.py` | Projeção de leitura dos campos finais, fontes, pendências e exportação do enriquecimento |
| `insights.py` | Indicadores dos painéis, ranking sem duplicação e amostra de revisão |
| `classifier.py` | Decisões explicáveis a partir das evidências por faixa |
| `spotify.py` | OAuth PKCE, renovação, leitura e gravação separadas |
| `evidence.py` | Validade de evidências, resultados tipados e histórico de consultas |
| `calibration.py` | Amostras 30/20, propostas, avaliação contrafactual e aprovação validada |
| `routes_review.py` e `routes_calibration.py` | Fluxos de revisão de idioma e calibração, com CSRF e trava compartilhados |
| `enrichment.py` | Correspondência conservadora de gravações e consultas externas |
| `service.py` | Importação, controle da sessão, revisão, prévias e recuperação |
| `analysis.py` e `jobs.py` | Filas por provedor, limitação de frequência, parada cooperativa e evidências por faixa |
| `main.py` | Rotas, validação das requisições e renderização |
| `templates/` e `static/` | Interface Vértice, editor visual e progresso |

`dashboard.css` concentra a apresentação dos painéis. `dashboard.mjs` atualiza gráficos e contadores a partir do evento local `genrefi:progress`, emitido pela consulta já existente. `presentation.mjs` contém as regras testáveis de busca, filtros e fase de sessão. Os dados iniciais são renderizados no servidor; gráficos e links permanecem disponíveis sem JavaScript. Animações são decorativas, com pausa persistida no navegador e suporte à preferência de movimento reduzido.

## Estado e consistência

O processo FastAPI serve as páginas e executa uma rotina pesada em uma thread de trabalho. Uma trava coordena jobs e edições, enquanto o painel continua disponível para leituras. Jobs são registrados com etapas e contadores. O estado de execução em `Setting` guarda o recorte escolhido, consultas ativas e até 200 eventos recentes, sem mudar o esquema SQL. As consultas rodam em pools independentes por fonte, enquanto o coordenador serializa as gravações das evidências. Um sinal de parada impede novos envios e aguarda os resultados em andamento. Uma fonte individual também pode ser pausada. No reinício, trabalhos em execução são marcados como interrompidos.

O banco SQLite usa WAL, chaves estrangeiras e transações. A importação só altera o catálogo depois de concluir todas as leituras. Cada consulta de enriquecimento salva seu resultado por fonte e faixa, permitindo reutilização após interrupção. O processamento conserva decisões confirmadas e reavalia decisões automáticas quando a versão da taxonomia mudar.

Prévias de sincronização guardam a revisão local, conteúdo e snapshot remoto, além das URIs desejadas. Antes da gravação, a aplicação confere novamente o estado. A criação guarda imediatamente o identificador remoto; em resposta incerta, uma marca estável na descrição permite localizar a playlist. A recomposição usa substituição inicial e lotes adicionais. A confirmação de sucesso depende da leitura final.

A limpeza conserva a seleção aprovada e recalcula as curtidas protegidas antes de cada lote. Uma retomada usa nova prévia, calculada com o estado atual do Spotify.

## Dados e segurança

Tokens e chave de sessão ficam em arquivos restritos do volume, separados dos backups do catálogo. Requisições de mudança exigem token CSRF e validação de origem. Os hosts aceitos são locais. O Compose publica a porta apenas em `127.0.0.1`.

As consultas externas usam identificadores quando disponíveis, título, artistas, versão e duração. Correspondências incertas produzem revisão. Tags por artista ficam fora do transporte de evidências de estilo. Letras são processadas na memória; o banco conserva somente resultados derivados e referências.

Logs de acesso ficam desativados no comando de produção para evitar registrar códigos OAuth da URI de retorno. As credenciais e dados pessoais são excluídos pelo fluxo explícito de desconexão. A conta conectada precisa corresponder à conta do catálogo.

## Evolução

O esquema atual é 2. A migração de 1 para 2 cria histórico de consultas, amostras, rótulos e avaliações dentro de uma transação, após backup. Falhas antigas ganham categoria desconhecida sem inferir códigos HTTP. A restauração aceita versões 1 e 2 e migra backups antigos; versões futuras são rejeitadas. Os perfis persistidos preservam as edições do usuário. Cada ajuste muda a versão da taxonomia e invalida prévias anteriores.

`workflow.mjs` controla seleção de origens, seleção de todas as músicas filtradas e o acompanhamento de consultas. `modal.mjs` abre playlists e faixas em um diálogo com navegação interna, abas acessíveis e links diretos para o Spotify. As listas remotas usam paginação de 50 músicas por consulta; a leitura do pop-up não importa faixas para o catálogo.

`GET /enrichment`, `/enrichment/details?uri=...` e `/enrichment/export.csv` usam somente o catálogo local. A projeção compartilha definições explícitas de campos entre tabela, ficha e CSV, aplica `fresh` e mantém separadas a evidência válida e a última tentativa. Consultas SQL carregam evidências, decisões e últimas tentativas em lotes restritos à seleção; a ficha limita o histórico a 30 registros. A tabela pagina 50 faixas, enquanto o CSV inclui toda a seleção com proteção contra fórmulas. Não há alteração de revisão, decisão ou fila nem chamada externa. A ficha apresenta apenas campos permitidos, sem respostas brutas, mensagens de erro livres, letras ou credenciais; links de referência descartam parâmetros. Conteúdo incompatível com a identidade atual fica oculto; a idade não invalida o cache. Preferências de colunas persistem em `localStorage`, sem dados musicais.

`playlist_builder.py` monta seleções localmente e fornece o mesmo resultado a `domain.playlist_tracks`, usado pela sincronização. A definição mantém a árvore de inclusão no JSON `Playlist.rules` e acrescenta opções `exclude`, `sort`, `limit` e `deduplicate`, sem migração de banco. Definições antigas preservam sua ordenação. `routes_playlists.py` gerencia rascunhos e simulações; `playlist-editor.mjs` edita os grupos e as opções. Prévias locais usam `Preview(kind="assembly")`, não alteram a revisão do catálogo e não podem ser executadas como sincronização. Salvar regras durante a coleta usa a transação protegida por `Service.reviewing`; sincronização e manutenção continuam exclusivas.

`classification_inputs.py` normaliza as entradas efetivas e define `ENGINE_VERSION`. `CatalogDecision` fixa apenas decisões automáticas aceitas e armazena resultado e hash, sem copiar letras ou respostas externas. `classify_saved(seal=True)` cataloga uma seleção; `refresh=True` autoriza substituição explícita das decisões automáticas. A coleta só fixa novas decisões ao concluir as fontes daquela faixa sem falhas. A migração de esquema 2 para 3 cria a tabela com backup prévio; restauração aceita versões 1, 2 e 3. Desconexão apaga as decisões com o restante dos dados da conta.

`tag_mapping.py` constrói o inventário de tags reais com escopo explícito, consulta a pesquisa editorial e valida rascunhos. `routes_tag_mapping.py` fornece `/tag-mappings`, detalhes, salvar/descartar e simulação. Rascunhos ficam em `Setting(lastfm_tag_drafts)`, com revisão individual para evitar sobrescrita, sob `Service.reviewing`, sem alterar a revisão da taxonomia. A simulação usa `classify(..., tag_mappings=[...])` somente em memória e `Preview(kind="tag_mapping")` com validade de 30 minutos. O fluxo normal de catalogação não carrega rascunhos nem recebe esse parâmetro. O Docker inclui o JSON da pesquisa. O histórico do modal preserva o formulário para voltar da simulação sem perder campos ainda não salvos.

`tag_families.py` é o vocabulário controlado de famílias aprovadas, separado da pesquisa e dos rascunhos. O classificador incorpora destinos de tags Last.fm diretas em suas condições normais, e destinos de álbum/artista apenas nas sugestões contextuais. `classification_inputs.py` inclui o vocabulário na assinatura e registra `rules-3`; snapshots anteriores continuam preservados. O inventário identifica famílias ativas e `POST /tag-mappings/catalog-family` cataloga somente a família pedida com evidências locais, sob a trava de revisão e sem atualizar decisões fixadas implicitamente.


## Avaliação de critérios

`CalibrationSample` fixa 50 gravações reais, excluindo as referências de `taxonomy.py`. `CalibrationItem` guarda 30 referências e 20 gravações de validação. Somente referências geram aliases; identidade de artista não é evidência de gênero. Os rótulos editoriais da amostra não alteram `Track`.

`RuleTrial` guarda resultados atuais e candidatos, decisões por faixa e revisões de catálogo e rótulos. A predição usa cópias dos perfis e ignora decisões e idiomas manuais. O caminho de aprovação antigo também passa pela validação: revisão atual, prazo de 30 minutos, suporte independente nas referências, automação e nenhum erro conhecido na validação. A aprovação recalcula os resultados e o suporte, faz backup e altera apenas o perfil e suas revisões.

`SourceAttempt` separa resultado da consulta de `Evidence`. Diagnósticos registram tentativas sem substituir evidências. Falhas e ausência de resultado novo preservam correspondências positivas anteriores; o classificador reutiliza resultados positivos da mesma identidade de gravação, sem vencimento automático.

A revisão de [termos Spotify de dezembro](spotify-2026.md) registra restrições e pendências de adequação. Funcionalidade implementada e permissão contratual são questões distintas; o desenvolvimento com IA não deve inspecionar conteúdo da conta real.

A página inicial possui três abas por `/?tab=overview|library|analysis`. `dashboard_view.py` calcula os indicadores em anel a partir das contagens locais, sem rede. `dashboard_data.py` compartilha seleções entre contadores e detalhes; `routes_dashboard.py` expõe listas, grupos de duplicatas e fichas somente de leitura em pop-ups, com paginação e sem chamadas ao Spotify. Gêneros usam a mesma regra de pertencimento e validade das contagens de classificação, incluindo o pai dominante. O mesmo modelo é usado na renderização inicial e na atualização pelo evento `genrefi:progress`. `account_data.py` normaliza os dados públicos do perfil, incluindo fotos HTTPS de domínios Spotify e Facebook CDN retornadas pela API. A antiga aba `statistics` é um alias de `analysis`; `/insights` continua compatível. `language_detection.py` contém o detector local versionado `lyrics-2`, e `routes_languages.py` constrói a fila somente com registros SQLite. A reidentificação usa IDs LRCLIB e revalida a gravação; a busca alternativa usa uma consulta normalizada com os mesmos critérios de identidade (`lyrics-search-4`). `Service.start` registra o tipo específico da tarefa na execução. A retomada intersecta a seleção anterior com a fila ainda elegível, preservando decisões aceitas e sem repetir outras fontes. Nenhuma letra é persistida.

`recording_reuse.py` reaproveita apenas resultados derivados de idioma entre gravações verificadas por ISRC, título, versão, créditos simétricos e duração. `Service.classify_cached(seal=True)` limita os destinos à seleção, registra o reaproveitamento com zero requisições e depois classifica. Um vocabulário explícito de campos impede copiar letras ou estilo; fontes conflitantes e decisões aceitas/manuais são preservadas.


`language_resolution.py` resolve o idioma de forma determinística com precedência manual, idiomas confiáveis e tags de idioma da gravação. O vocabulário brasileiro aprovado pelo usuário é uma regra pessoal explícita e entra no fingerprint `rules-4`. Tags contextuais não participam. `Service.resolve_language_data()` aplica os dados locais e pode refinar apenas o idioma de decisões automáticas incertas, mantendo gênero e datas; não faz consultas.

`language_metadata.py` valida os idiomas declarados nas obras de relações `performance`. Traduções, múltiplos idiomas e dados incompletos exigem revisão. As consultas MusicBrainz incluem `work-rels`, respeitando o limitador existente. `/languages/query-metadata` consulta somente gravações verificadas ainda sem essa versão de metadados. `language_tasks.py` identifica as tarefas atuais e lê os marcadores antigos para retomar apenas pendências. Letras e áudio não são necessários.

Tarefas explícitas de idioma também incluem decisões automáticas com `und`/`mul`. Ao terminar cada faixa sem falha, `Analyzer` chama `classify_one(refine_language=True)` para refinar apenas seu idioma elegível e manter gênero, datas e revisão humana. A coleta comum mantém `refine_language=False`. A resolução restringe decisões e evidências à seleção SQL para evitar carregar o catálogo inteiro por faixa.

`lyrics_fallback_queries` diferencia a busca normalizada anterior da nova busca por título. A retomada de negativos `lyrics-search-3` usa somente a estratégia nova. `choose_lyrics` mantém as verificações de identidade e exige duração na resposta quando conhecida no catálogo. `language_pending.py` projeta causas de pendência em lote, sem novas consultas nem alterações.


## Idiomas por identificadores diretos

`wikidata_direct.py` valida os identificadores Spotify/ISRC e reaproveita somente os MBIDs já verificados. Cada ramo SPARQL possui seus próprios `VALUES`, com predicados fixos; os filtros não dependem de variáveis de outro ramo. A verificação opcional de qualificadores repete as chaves no seu escopo para evitar varredura global do grafo. `wikidata-language-2` corrige a consulta anterior por MBID, e `wikidata-direct-1` versiona o caminho direto.

`language_direct.py` executa somente o provedor `wikidata_direct`, em lotes de até 50 chaves. Ele compartilha transporte, limite e cancelamento do Wikidata, mantém as evidências anteriores em seu próprio namespace, registra respostas por faixa e contabiliza a requisição do lote somente na primeira entrada. A seleção exclui arquivos locais, idiomas conhecidos e confirmações humanas. Cada resultado é persistido com a decisão independente de idioma, preservando os campos de catalogação. Uma resposta negativa concluída não é repetida; falhas e identificadores alterados continuam elegíveis.

`POST /languages/lookup-identifiers` inicia a tarefa `direct`; a retomada usa sua fila específica. A página mostra os totais do catálogo Spotify e informa os arquivos locais separadamente. A consulta local de idiomas e a confirmação em lote originada nessa página respeitam o mesmo recorte. Nenhuma dessas operações atribui gêneros nem escreve no Spotify.

O loading visual compartilhado fica em `static/loading.mjs` (`createLoading`) e `static/loading.css`, com uma macro equivalente em `_loading.html`. A soundwave anima por transformação sem alterar o layout. `modal.mjs` instala o loading antes de abrir o diálogo, e o quadro usa dimensões estáveis com rolagem apenas do conteúdo.
