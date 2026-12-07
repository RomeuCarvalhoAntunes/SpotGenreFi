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
| `insights.py` | Indicadores dos painéis, ranking sem duplicação e amostra de revisão |
| `classifier.py` | Decisões explicáveis a partir das evidências por faixa |
| `spotify.py` | OAuth PKCE, renovação, leitura e gravação separadas |
| `enrichment.py` | Correspondência conservadora de gravações e consultas externas |
| `service.py` | Importação, controle da sessão, revisão, prévias e recuperação |
| `analysis.py` e `jobs.py` | Filas por provedor, limitação de frequência, parada cooperativa e evidências por faixa |
| `main.py` | Rotas, validação das requisições e renderização |
| `templates/` e `static/` | Interface Vértice, editor visual e progresso |

`dashboard.css` concentra a apresentação dos painéis. `dashboard.mjs` atualiza gráficos e contadores a partir do evento local `spotgenrefi:progress`, emitido pela consulta já existente. `presentation.mjs` contém as regras testáveis de busca, filtros e fase de sessão. Os dados iniciais são renderizados no servidor; gráficos e links permanecem disponíveis sem JavaScript. Animações são decorativas, com pausa persistida no navegador e suporte à preferência de movimento reduzido.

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

A versão inicial do esquema é 1. Uma evolução de estrutura deve incluir migração explícita e backup antes da aplicação. Os perfis persistidos preservam as edições do usuário. Cada ajuste muda a versão da taxonomia e invalida prévias anteriores.

`workflow.mjs` controla seleção de origens, seleção de todas as músicas filtradas e o acompanhamento de consultas. `modal.mjs` abre playlists e faixas em um diálogo com navegação interna, abas acessíveis e links diretos para o Spotify. As listas remotas usam paginação de 50 músicas por consulta; a leitura do pop-up não importa faixas para o catálogo.
