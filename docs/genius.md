# Genius: API gratuita de metadados

Crie um cliente em https://genius.com/api-clients. Use `GenreFi` como nome, mantenha o ícone padrão e informe o endereço do repositório em **App Website URL**. O **Redirect URI** pode ficar vazio: esta integração usa **Client Access Token**, sem login OAuth de usuários do Genius.

Depois de salvar, gere o Client Access Token e preencha localmente:

```dotenv
GENIUS_ACCESS_TOKEN=
```

Reinicie a aplicação. A tela de configurações informa apenas se o token está configurado; o valor nunca é renderizado. O token é enviado em `Authorization: Bearer`, exclusivamente para `api.genius.com`, sem colocá-lo em URLs. O Docker lê a mesma variável pelo `.env`.

A integração consulta `/search` e `/songs/{id}`. Só aceita uma correspondência única de título e artista principal, conferida novamente no detalhe. Somente o campo `language` da própria música pode definir um idioma; idioma do artista, descrição, interface e existência de uma página não substituem esse campo. Sem idioma explícito, a música permanece pendente.

O vínculo do Genius é com a música e seus créditos, sem confirmação de ISRC da gravação. Por isso a correspondência fica identificada como regra pessoal de título e artista principal, com URL, ID Genius e idioma declarado nos detalhes. Ela não substitui idiomas conhecidos nem confirmações manuais, e não altera gêneros ou datas.

Não usamos `lyricsgenius`, scraping de letras, APIs privadas ou serviços pagos intermediários. Não há Client Secret ou nova dependência Python para essa integração. O acesso gratuito à API não garante cobertura para todas as músicas.

As consultas passam por um limitador de uma requisição por segundo, respeitam `Retry-After` e compartilham o orçamento de três falhas por música. Erros de autorização ou limite pausam o Genius, sem preencher idiomas nem cancelar outras fontes. Resultados completos, positivos ou negativos, são salvos por identidade e versão de busca, sem vencimento por tempo.
