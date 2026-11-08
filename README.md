# Vértice Music

Classificador pessoal de músicas e gerador de playlists inteligentes para Spotify. O projeto separa **sugestão automática**, **decisão do usuário** e **alterações na conta Spotify**. O guia de leitura e o mapa visual estão no repositório irmão `vertice-ai-lab`.

## Começar

Requisitos: Docker Desktop (Windows/macOS) ou Docker Engine + Compose (Linux) e uma conta Spotify Premium para a integração atual.

1. Crie um aplicativo **Web API** no [Spotify Developer Dashboard](https://developer.spotify.com/dashboard). Cadastre exatamente `http://127.0.0.1:8000/auth/callback` como Redirect URI. O fluxo usa Authorization Code com PKCE; `localhost` não é aceito pelo Spotify. [Documentação](https://developer.spotify.com/documentation/web-api/concepts/redirect_uri).
2. Copie `.env.example` para `.env` e preencha `SPOTIFY_CLIENT_ID` e `MUSICBRAINZ_CONTACT` com um endereço de contato seu. O script de início também cria `.env` se ele não existir.
3. Inicie o app:

   | Plataforma | Iniciar | Parar |
   | --- | --- | --- |
   | Windows PowerShell | `.\run.ps1` | `.\stop.ps1` |
   | Linux/macOS | `./run` | `./stop` |

4. Abra <http://127.0.0.1:8000>. Conecte Spotify, cadastre sua taxonomia e sincronize a biblioteca. A interface continua acessível sem credenciais, mas não importa músicas até a conexão.

No PowerShell que bloqueia scripts locais, use `powershell -ExecutionPolicy Bypass -File .\run.ps1`. Para ver logs: `docker compose logs -f web`. Testes: `docker compose run --rm web pytest -q`.

### Demonstração sem conta Spotify

Use um volume separado com músicas fictícias: `docker compose -f compose.demo.yaml run --rm web python -m app.demo`, depois `docker compose -f compose.demo.yaml up --build -d` e abra <http://127.0.0.1:8001>. O modo de demonstração desativa conexão, importação e alterações na conta Spotify. Para parar: `docker compose -f compose.demo.yaml down`.

## Fluxo de trabalho

1. **Importar:** curtidas e playlists próprias ou colaborativas; as classificações existentes são preservadas. Playlists apenas seguidas não entram no catálogo inicial porque o endpoint de itens retorna `403` fora das playlists próprias ou colaborativas. [Spotify Web API](https://developer.spotify.com/documentation/web-api/reference/get-playlists-items).
2. **Definir gêneros:** cadastre principais e subgêneros. Em híbridos, escolha as duas origens e a dominante. Crie um rascunho de playlist para cada gênero que deseja publicar.
3. **Enriquecer e revisar:** o MusicBrainz procura gravação, gêneros externos, data e idioma da obra. A região sugerida a partir do idioma é uma heurística, não uma afirmação de nacionalidade. Revise português de Portugal, espanhol da Espanha, músicas mistas e instrumentais.
4. **Treinar:** confirme exemplos de pelo menos dois gêneros; o modelo local produz sugestões. A aceitação automática só é habilitada para um gênero quando a validação separada atingir a precisão exigida no código. Verifique as métricas e revise erros.
5. **Simular:** crie regras com grupos E/OU. As prévias ordenam por lançamento da gravação (correção manual → MusicBrainz → álbum Spotify), mais recente primeiro.
6. **Publicar em etapas:** após o catálogo ficar completo e cada gênero atribuído estar coberto por uma playlist, gere playlists privadas e confira no Spotify. Reduza as curtidas a 50 apenas depois de verificar que todas estão nessas playlists; o app cria um backup das URIs. Essa redução faz nova importação, então regenere as playlists privadas antes de torná-las públicas.

O app liga o servidor apenas a `127.0.0.1`. Tokens e o banco ficam em `data/`, fora do Git. Não publique `data/` nem `.env`. Para demonstrar o projeto no portfólio, use dados fictícios ou anonimizados.

## Limites conhecidos

- A Web API não disponibiliza letras completas neste fluxo. O idioma é buscado na obra do MusicBrainz quando possível; ausências exigem revisão. O serviço pede User-Agent identificável e, em média, no máximo uma chamada por segundo. [MusicBrainz API](https://musicbrainz.org/doc/MusicBrainz_API/Rate_Limiting).
- Arquivos locais do Spotify aparecem no inventário, mas são excluídos da publicação por padrão, pois a Web API não pode adicioná-los a playlists. [Spotify Playlists](https://developer.spotify.com/documentation/web-api/concepts/playlists).
- O backup de curtidas registra URIs e datas anteriores. Recurtir depois pode alterar a data de inclusão no Spotify; por isso a remoção exige verificação prévia.
- O modelo aprende apenas com classificações confirmadas por você. Ele usa metadados e nomes de playlists localmente, com base na autorização específica informada para este projeto. O acordo não está armazenado neste repositório.
- Uso inicial pessoal e não comercial. Uma oferta pública do aplicativo exigiria rever permissões, condições das fontes de dados, privacidade e infraestrutura.

Veja [especificação](docs/spec.md) e [arquitetura](docs/architecture.md).
