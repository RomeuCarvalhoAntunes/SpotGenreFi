# Spotify: revisão de 13 de dezembro de 2026

## O que mudou

O anúncio de **8/12/2026** criou os níveis Personal, Business e Partner. O antigo Development Mode tornou-se Personal. Para desenvolvedores existentes, os termos e a política atualizados passam a valer em **7/1/2027**; novos desenvolvedores já precisam atendê-los ao cadastrar-se. O anúncio não concede uma exceção geral para projetos privados. [Anúncio oficial](https://developer.spotify.com/blog/2026-12-08-updates-to-spotify-for-developers).

Personal atende projetos pessoais e não comerciais e exige Premium do proprietário. A documentação de acesso informa o proprietário mais até cinco usuários autorizados. O painel do aplicativo é a referência para o nível contratado. [Níveis de acesso](https://developer.spotify.com/personal/documentation/web-api/concepts/access-tiers).

Desde julho, o limite publicado é de **25 aplicativos por conta**, com cotas compartilhadas; a restrição de um Client ID anunciada em fevereiro já foi substituída. Um HTTP 429 com `QUOTA_EXCEEDED` indica esgotamento da cota. [Changelog de julho](https://developer.spotify.com/personal/documentation/web-api/references/changes/july-2026).

Em dezembro foram restauradas consultas em lote, incluindo várias faixas. A documentação também corrigiu a restrição de leitura: playlists de usuários acessíveis podem ser lidas mesmo sem propriedade ou colaboração, respeitando visibilidade e autorização. Isso não permite editar playlists de terceiros. [Changelog de dezembro](https://developer.spotify.com/personal/documentation/web-api/references/changes/december-2026).

Refresh tokens têm validade de seis meses desde a autorização. Renovar o access token não amplia esse prazo. A resposta `invalid_grant` exige descartar o token e conectar novamente. [Expiração oficial](https://developer.spotify.com/blog/2026-06-18-refresh-token-expiration).

## Impacto no projeto

Os termos distinguem código desenvolvido com IA de conteúdo enviado à IA. Permitem documentação, APIs e materiais de exemplo para desenvolvimento, com condições sobre retenção, treinamento e divulgação pelo fornecedor da ferramenta. Proíbem enviar outros conteúdos Spotify a ferramentas de desenvolvimento com IA. A definição inclui metadados, playlists e dados de usuários, além de áudio. Não usar respostas reais, bancos, logs de biblioteca ou capturas de conta para depuração com o agente. Os termos também limitam armazenamento e cache: o catálogo atual exige revisão de retenção e atualização, não armazenamento indefinido de metadados. [Termos, seções II e IV](https://developer.spotify.com/terms).

A política publicada restringe integração com conteúdo de outros serviços, incluindo letras; análise de conteúdo Spotify; ingestão de conteúdo em modelos de IA; e nomes iniciados por “Spot”. Exige também atribuição e diferenciação visual. **O uso pessoal, o processamento local e a ausência de armazenamento de letras não demonstram, por si, conformidade.** Essas cláusulas afetam diretamente enriquecimento, detecção de idioma, classificação e o nome anterior SpotGenreFi. Não há nesta revisão uma autorização do Spotify para esses usos. [Política, seções II, III e VI](https://developer.spotify.com/policy).

## Alterações técnicas e pendências

- O cliente mantém endpoints atuais de itens de playlists e biblioteca e respeita 429. A lista de origens agora considera as playlists retornadas pela API, em vez de filtrar apenas próprias e colaborativas.
- A vinculação usa `account_id` estável quando disponível nos dois perfis, mantendo conferência por `id` nos catálogos antigos. [Campo introduzido em maio](https://developer.spotify.com/personal/documentation/web-api/references/changes/may-2026).
- Uma renovação rejeitada por `invalid_grant` remove as credenciais expiradas. A interface permite reconectar; o catálogo permanece local.
- O diagnóstico é explícito e limitado a uma gravação por fonte selecionada, com tentativas limitadas. A verificação técnica desta entrega utiliza entradas de domínio e SQLite temporário, sem consultar a biblioteca real ou enviar seu conteúdo à IA.
- Calibração e avaliação usam regras locais explicáveis; não treinam modelos. Isso não resolve automaticamente as demais restrições da política.
- O nome foi atualizado para **GenreFi**, mantendo Vértice como identidade visual. As variáveis, preferências e marcas antigas continuam reconhecidas para preservar dados e vínculos.
- **Decisão do usuário para o MVP:** manter MusicBrainz, Last.fm e LRCLIB até validar o fluxo completo, operando apenas localmente. A revisão das demais integrações ficará para depois dessa validação. Essa decisão não representa autorização do Spotify ou conclusão de conformidade.
- **Pendências de adequação:** esclarecer a permissão para classificação e enriquecimento com letras; revisar retenção, exportações e atribuição. Nenhum dado do catálogo foi excluído nesta atualização.

A implementação funcional do plano não equivale a uma conclusão jurídica de conformidade. As referências acima documentam os pontos concretos que precisam ser resolvidos para o uso da integração sob a política atualizada.
