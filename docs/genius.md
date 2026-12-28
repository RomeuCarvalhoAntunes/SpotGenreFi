# Genius: API de identidade e scraping de texto e tags

Crie um cliente em https://genius.com/api-clients. Use `GenreFi` como nome, mantenha o ícone padrão e informe o endereço do repositório em **App Website URL**. O **Redirect URI** pode ficar vazio: esta integração usa **Client Access Token**, sem login OAuth de usuários do Genius.

Depois de salvar, gere o Client Access Token e preencha localmente:

```dotenv
GENIUS_ACCESS_TOKEN=
```

Reinicie a aplicação. A tela de configurações informa apenas se o token está configurado; o valor nunca é renderizado. O token é enviado em `Authorization: Bearer`, exclusivamente para `api.genius.com`, sem colocá-lo em URLs. O Docker lê a mesma variável pelo `.env`.

A integração consulta `/search` e `/songs/{id}`. Só aceita uma correspondência única de título e artista principal, conferida novamente no detalhe. Nessa etapa da API, o campo `language` da própria música registra um candidato; idioma do artista, descrição, interface e existência de uma página não substituem esse campo. Mesmo quando existe idioma explícito, a API isolada não altera o idioma: a etapa Genius confere o texto por scraping. Sem texto suficiente, seguem as alternativas.

O vínculo do Genius é com a música e seus créditos, sem confirmação de ISRC da gravação. Por isso a correspondência fica identificada como regra pessoal de título e artista principal, com URL, ID Genius e idioma declarado nos detalhes. Ela não substitui idiomas conhecidos nem confirmações manuais, e não altera gêneros ou datas.

Não usamos APIs privadas, serviços pagos intermediários ou `lyricsgenius`. A API oficial identifica a página; o coletor **Genius · scraping da faixa** lê o HTML público para obter as tags associadas à música e analisar o texto disponível. A página precisa confirmar novamente ID Genius, título e artista principal. Tags do artista ou do álbum não são herdadas. As tags da obra aparecem como contexto nos detalhes, sem virar automaticamente tags verificadas da gravação para classificar gêneros.

O scraper respeita `robots.txt`, não contorna bloqueios, não executa JavaScript e não carrega áudio ou vídeo. Letras ficam apenas em memória: persistimos URL, hash, contagens por idioma, versão do detector e resultado. Não persistimos HTML ou letras. Uma divergência entre metadado e texto fica registrada sem substituir o idioma analisado no texto. Sem texto suficiente, o idioma permanece pendente; uma tag de país, gênero, nome repetido ou ausência de letra não define idioma nem instrumental. A marcação textual exclusivamente `[Instrumental]` é evidência explícita de instrumental.

Em **Análise → Atualizar tags, idiomas e datas → Fontes e opções da coleta**, selecione Genius e Last.fm. As duas filas rodam em paralelo com um worker independente para cada scraping; o Genius mantém intervalo mínimo de dois segundos entre requisições ao site. A parada de uma fonte não interrompe a outra. As decisões de uma faixa são aplicadas depois que todas as fontes selecionadas terminam, para não depender da ordem das respostas. Consultas concluídas são reutilizadas, inclusive buscas negativas; não há vencimento por tempo. Descobertas válidas da API são preservadas mesmo quando a página falha.

No fluxo exclusivo **Buscar idiomas**, API e scraping ficam juntos na etapa Genius, antes do Vagalume, apenas para as músicas ainda pendentes. A ordem das etapas de idioma continua fixa. A API usa no máximo uma requisição por segundo; o site usa no máximo uma a cada dois segundos. Não há Client Secret ou nova dependência Python. A disponibilidade de uma página não garante letra suficiente nem cobertura para todas as músicas.

A API e o scraping respeitam seus próprios intervalos e `Retry-After`, com até três falhas por música nessa coleta. Erros de autorização pausam a fonte; limites de requisição aplicam espera. As demais fontes continuam e nenhum erro preenche idiomas. Resultados completos, positivos ou negativos, são salvos por identidade e versão de busca, sem vencimento por tempo.
