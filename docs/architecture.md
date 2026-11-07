# Arquitetura

```mermaid
flowchart LR
  S[Spotify Web API] --> I[Importador paginado]
  I --> D[(SQLite local)]
  M[MusicBrainz] --> E[Enriquecimento com fila]
  E --> D
  D --> C[Classificador local]
  C --> R[Painel de revisão]
  R --> D
  D --> Q[Motor de regras E/OU]
  Q --> P[Prévia e portão]
  P -->|ação explícita| S
```

O servidor FastAPI serve páginas Jinja; HTMX melhora a busca de faixas quando disponível, com formulários tradicionais como alternativa. SQLite guarda rótulos, origens e estado de publicação em um volume Docker. A importação coleta todas as páginas antes de substituir as origens numa transação. O enriquecimento salva cada faixa separadamente para poder retomar após interrupção.

O classificador usa TF-IDF de caracteres e regressão logística. A validação reserva 25% dos exemplos confirmados quando há dados suficientes; uma classe só recebe aceitação automática com precisão observada de pelo menos 95%, três previsões validadas e confiança individual de 90%. As demais previsões ficam como sugestões. Esses limiares são deliberadamente conservadores e devem ser revistos com a taxonomia real.

As regras são JSON validado e avaliado em Python; nenhum texto do usuário é executado como código ou interpolado em SQL. Alterações de rótulos, regras ou importação invalidam a marca de sincronização, exigindo nova geração privada antes da publicação pública.

O servidor usa OAuth Authorization Code com PKCE. A Web API é acessada sequencialmente com tratamento de `429` e novas tentativas; o MusicBrainz recebe User-Agent e espaçamento entre chamadas. As operações que modificam Spotify ficam atrás de ações explícitas no painel. O volume `data/` contém tokens e backup de curtidas e deve permanecer privado.
