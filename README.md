# GenreFi

Catálogo pessoal do Spotify com classificação por faixa e playlists inteligentes. A interface segue a identidade visual da Vértice, com Inter nos títulos, fonte de sistema nos textos e verde em detalhes.

A revisão das mudanças de dezembro de 2026 e dos impactos sobre nome, letras, classificação e retenção está em [Spotify em 2026](docs/spotify-2026.md). A entrega funcional não atesta conformidade com a política atualizada.

## Iniciar com Docker

Pré-requisitos: Docker com Compose e permissão para executar o Docker no seu computador.

1. Copie `.env.example` para `.env` se você ainda não tiver um arquivo de configuração.
2. Cadastre uma aplicação pessoal no [Spotify for Developers](https://developer.spotify.com/dashboard). O responsável pela integração precisa de Premium.
3. Preencha `SPOTIFY_CLIENT_ID` e `SPOTIFY_REDIRECT_URI` no `.env`, utilizando a URI já cadastrada no Spotify. Para um aplicativo novo, o padrão é `http://127.0.0.1:8000/auth/callback`.
4. Preencha `MUSICBRAINZ_CONTACT` com um contato válido. ListenBrainz não precisa de chave. Para Discogs, gere um token pessoal em [Configurações → Desenvolvedores](https://www.discogs.com/settings/developers) e preencha `DISCOGS_TOKEN`. Last.fm é opcional: `LASTFM_API_KEY` requer Pro na conta proprietária da chave.
5. Execute `./run` no Linux ou `./run.ps1` no PowerShell.
6. Abra [GenreFi local](http://127.0.0.1:8000), conecte sua conta nas configurações e selecione as origens.

O comando `./run` inicia o Docker em segundo plano e libera o terminal. `./stop` ou `./stop.ps1` encerra a aplicação. Os volumes do Docker conservam o catálogo e os backups entre sessões. A remoção dos volumes apaga esses dados.

## Iniciar com Python local

Com Python 3.13 ou 3.14 instalado, execute `./run --local` no Linux ou `./run.ps1 -Local` no PowerShell. O comando prepara o ambiente `.venv`, garante as dependências e inicia a aplicação em segundo plano com seu `.env`. Para encerrar, use `./stop --local` ou `./stop.ps1 -Local`. Os logs ficam em `.runtime/server.log`. Uma segunda execução reutiliza a instância que já está rodando.

Na configuração atual, abra [GenreFi local](http://127.0.0.1:5173). O comando usa `GENREFI_PORT` e confere sua correspondência com a porta da callback.

Clique em **Conectar Spotify**, disponível no topo da interface e na página inicial. Após autorizar sua conta, abra **Biblioteca**, selecione as origens e use **Importar e analisar selecionadas**. O catálogo inicia vazio e recebe apenas dados importados da conta conectada.

O caminho de retorno é criado a partir de `SPOTIFY_REDIRECT_URI`. Por exemplo, para uma URI já cadastrada como `http://127.0.0.1:5173/api/auth/callback`, use esse valor e `GENREFI_PORT=5173`, acessando a aplicação em `http://127.0.0.1:5173`. O caminho escolhido precisa estar livre das demais páginas da aplicação. As credenciais são guardadas somente no volume local, com permissões restritas.

Em **Configurações**, a seção **Preparação para a primeira sessão** indica os requisitos de importação e as fontes opcionais ainda sem configuração. Essa conferência é local; a autorização salva e a disponibilidade dos serviços são verificadas nas consultas.

## Atualização do nome

O aplicativo agora se chama **GenreFi**. O `.env.example` usa `GENREFI_DATA_DIR` e `GENREFI_PORT`; as variáveis anteriores `SPOTGENREFI_*` continuam aceitas como alternativa, sem precisar editar credenciais ou a callback. Quando ambos os nomes estiverem preenchidos, `GENREFI_*` tem prioridade.

O catálogo e o volume Docker mantêm suas localizações. Preferências de tema e animações e os identificadores antigos das playlists continuam reconhecidos. A renomeação não dispara gravações no Spotify.

O MVP utiliza MusicBrainz, ListenBrainz, Discogs, Last.fm e LRCLIB, conforme a decisão de validar primeiro o fluxo completo. A execução permanece local: Python vinculado a `127.0.0.1` e Docker publicado apenas nessa interface. As consultas aos provedores e ao Spotify continuam usando a internet. As pendências de adequação dos serviços ficam registradas em [Spotify em 2026](docs/spotify-2026.md) para revisão após a validação do MVP.

## Como usar uma sessão

1. Abra **Análise** e escolha **Biblioteca toda**, **Playlists e curtidas** ou **Músicas específicas**. A seleção individual usa faixas já importadas. Na barra inferior, clique em **Próximo**, confira a escolha e confirme para continuar. A barra mostra a etapa atual e quantas ainda faltam. A importação não consulta fontes de enriquecimento.
2. Em **Enriquecer**, confira a quantidade selecionada e inicie **Buscar dados pendentes**. Nas opções, escolha fontes e consulte os tempos registrados. Resultados concluídos são reutilizados.
3. Acompanhe a sessão e, se necessário, use **Parar sessão** ou **Parar fonte**. Os detalhes mostram as consultas sem tokens ou letras. **Retomar sessão** preserva a seleção e o trabalho concluído.
4. Avance para **Idiomas** e complete as pendências da mesma seleção. A busca automática percorre as fontes em ordem, mantendo a inferência pelo título como opção final.
5. Em **Gêneros**, defina ou confira suas categorias e subgêneros. Depois, **Calibrar** permite preparar uma amostra real da seleção. Uma amostra nova exige 50 gravações elegíveis; também é possível continuar com os critérios existentes.
6. Em **Classificação**, aplique os critérios aos dados salvos, sem novas consultas externas. **Revisão** reúne as pendências da seleção; as confirmações manuais ficam preservadas.
7. Avance para **Gerar playlists**. Defina as regras e a ordem, confira a prévia e confirme antes de publicar no Spotify. **Limpar curtidas** continua separado, com prévia e proteção das 50 mais recentes.

As origens não selecionadas ficam preservadas no catálogo. Falhas e paradas conservam os resultados já salvos. O dashboard reúne cinco abas: **Visão geral**, com perfil Spotify, músicas únicas, curtidas, playlists e suas capas; **Biblioteca**, com compartilhamento, possíveis duplicatas e arquivos locais; **Gêneros**, entre Biblioteca e Progresso, com os anéis de gêneros e subgêneros; **Progresso**, com arquivos locais, idiomas definidos e músicas com datas, e pendências; **Fontes e tags**, com três anéis de tags disponíveis (da faixa, do álbum e do artista) e um anel para cada serviço. A presença de tags não indica enriquecimento completo. Os serviços contam músicas distintas com correspondência salva e válida; variantes de API e scraping são agrupadas. Tags de álbum e artista contam como contexto de enriquecimento, sem confirmar o gênero da faixa. Os indicadores aparecem em anéis e abrem pop-ups de dados, sem iniciar revisões ou consultas externas. Os gêneros cadastrados ficam na aba própria, com expansão para baixo e detalhes em pop-ups. A foto do perfil usa o endereço retornado pelo Spotify, inclusive quando hospedado no CDN do Facebook.

Em **Dados das músicas**, compare os campos salvos após o enriquecimento. Escolha grupos de colunas ou personalize os campos visíveis; a preferência fica neste navegador. Busque por música, artista, álbum, ISRC ou URI e filtre por origem importada, classificação, serviço, resultado ou campo ausente. Clique na música para abrir todos os campos com suas origens, resultados de cada serviço e histórico das últimas 30 consultas. Tags diretas ficam separadas de tags de álbum/artista; falhas recentes aparecem separadas de correspondências válidas já salvas. Dados incompatíveis com a identidade atual não são apresentados como válidos; a idade não invalida dados salvos. **Exportar tabela completa** inclui todas as colunas e todas as páginas da seleção, em CSV. A tela funciona durante a coleta, lê apenas os dados locais e não dispara novas consultas; use **Atualizar visão** para acompanhar mudanças.

Em **Playlists → Criar playlist**, combine regras de inclusão e exclusão por gênero, idioma, ano, origem, curtidas, título, artista, álbum, duração ou tipo de classificação. Escolha até três critérios de ordenação, um limite opcional e o tratamento de repetições. Sem condições de inclusão, a montagem considera todo o catálogo aprovado. As origens disponíveis nos filtros são as já importadas.

Em **Músicas → Catalogar esta seleção**, a aplicação usa as evidências salvas e fixa as decisões automáticas aceitas. Rodar novamente, reiniciar ou receber novas consultas não substitui essas decisões. As pendências continuam como sugestões e as confirmações manuais têm prioridade. Para substituir uma decisão automática por novos dados ou regras, abra **Atualizar classificações já catalogadas → Recatalogar seleção com dados atuais**. Se as regras mudarem, decisões antigas só voltam à sincronização após essa atualização explícita. A ficha da faixa e o CSV mostram a versão do classificador e a assinatura da decisão.

Use **Conferir montagem** para abrir uma prévia local com a sequência de faixas, duração total e motivos de exclusão. Você pode abrir os detalhes das músicas e voltar sem perder a edição. **Salvar playlist** guarda as regras localmente, inclusive durante a coleta. Para aplicar ao Spotify, volte à lista de playlists, use **Conferir mudanças** e confirme a prévia de sincronização após a coleta terminar.

As fontes têm filas independentes: MusicBrainz com uma consulta por vez e intervalo mínimo de 1,1 segundo; Last.fm pela API e LRCLIB com até quatro consultas simultâneas por padrão. Last.fm por scraping usa uma página por vez, com intervalo mínimo de cinco segundos. ListenBrainz consulta até 1.000 gravações por lote em POST de metadados. Identidades já verificadas em cache entram imediatamente, mesmo com outra consulta lenta no MusicBrainz. Discogs permite dois workers por padrão (`DISCOGS_WORKERS`, de 1 a 4), com intervalo mínimo de 1,1 segundo e reutilização da busca e dos detalhes do álbum durante a execução. `LASTFM_WORKERS` e `LRCLIB_WORKERS` aceitam de 1 a 8. Os intervalos locais, `Retry-After` e a pausa por limite continuam valendo ao aumentar os workers. As consultas passam pelo cliente real; a velocidade depende das respostas e limites dos provedores. Veja as regras oficiais de [MusicBrainz](https://musicbrainz.org/doc/MusicBrainz_API/Rate_Limiting) e [Last.fm](https://www.last.fm/api/tos).

Cada fonte agora tem uma fila limitada própria. Uma consulta lenta ou em recuperação no MusicBrainz não prende a fila de Discogs, LRCLIB ou Last.fm. O ListenBrainz exige identidade verificada, carrega previamente os identificadores válidos já salvos e agrupa identidades por até dez segundos e envia o lote parcial imediatamente quando a fila MusicBrainz termina. Faixas sem identificador não recebem erros de um lote no qual não foram consultadas. O painel mostra a fonte aguardando recuperação, o tempo restante e a conclusão de cada fonte separadamente. O progresso de uma música conta o encerramento das fontes selecionadas; a classificação já utiliza os resultados disponíveis e é reavaliada a cada resposta. Resultados válidos não são consultados novamente.

Desde 1º de dezembro de 2026, as consultas de metadados do Last.fm exigem Pro na conta proprietária da chave. O código 33 é apresentado como restrição de acesso, com pausa da fonte durante a sessão. As demais fontes continuam funcionando. Veja o [anúncio do Last.fm](https://support.last.fm/t/api-update-pro-will-not-be-required-to-use-scrobbling-methods/121188).

Para conferir os resultados em uma planilha, use **Exportar seleção em CSV** no catálogo. O relatório inclui todas as páginas da seleção atual, respeitando a busca e os filtros de gênero, classificação e idioma. Ele apresenta gênero principal, subgênero, sugestões, motivo, data e necessidade de revisão. O pai dominante determina o gênero principal dos subgêneros. A exportação utiliza somente o catálogo local e pode ser feita durante uma análise. O arquivo usa UTF-8 e separador ponto e vírgula; valores que uma planilha poderia interpretar como fórmulas recebem um apóstrofo inicial para permanecerem como texto.

## Last.fm por scraping · experimental

O sistema informa explicitamente **Last.fm · scraping** nas configurações, análise e diagnóstico. As evidências registram o método de coleta; dados anteriores da API continuam identificados como API. O histórico das novas consultas inclui “Last.fm por scraping”.

Para ativar localmente, use `LASTFM_MODE=web`. Se já tiver Google Chrome instalado, configure `LASTFM_BROWSER_CHANNEL=chrome`; caso contrário, deixe o canal vazio e instale o navegador com `.venv/bin/python -m playwright install chromium`. O modo `LASTFM_MODE=api` continua disponível e exige Pro na conta proprietária da chave. O scraping das páginas públicas não usa essa chave.

`LASTFM_BROWSER_HEADLESS=false` abre o navegador com janela na sessão gráfica local. Mantenha essa janela aberta durante a coleta. No teste de diagnóstico, o modo sem janela recebeu HTTP 406; o navegador com janela acessou a mesma faixa com HTTP 200 e obteve tags reais do artista como contexto. Isso não garante cobertura ou acesso permanente. O programa usa Chrome normal, sem mascarar automação. O Docker mantém `LASTFM_BROWSER_HEADLESS=true`, pois não possui sessão gráfica; esse modo pode ser bloqueado pelo site.

O navegador tem sandbox ativado, perfil temporário e um único worker. Há intervalo mínimo de cinco segundos entre páginas, inclusive nos fallbacks. Ele é reutilizado durante a sessão e fechado ao concluir ou parar. O programa não utiliza seu perfil pessoal ou salva cookies em disco; o contato MusicBrainz é enviado somente ao MusicBrainz.

A sequência é **faixa → álbum → artista**. O adaptador verifica título, crédito, versão e duração quando disponível, e exige que a seção de tags esteja vinculada à página correta. Não visita as páginas `+tags`; lê a seção já exibida na página principal. Se faltarem tags seguras da faixa, tenta o álbum e depois o artista. Tags do álbum/artista são conservadas em campos próprios, geram somente sugestões para revisão e não entram na aceitação automática nem na calibração de gêneros.

A [pesquisa de correspondências das tags](docs/lastfm-tag-research.md) reúne significados, fontes e propostas de ampliação do vocabulário, com um [mapa estruturado](docs/lastfm-tag-candidates.json). As propostas permanecem separadas das regras ativas e não modificam idiomas nem decisões fixadas.

Em **Tags do Last.fm**, veja as tags reais por frequência, pesquise por termo ou gênero e filtre critérios existentes, propostas e rascunhos. Cada tag abre um pop-up com sua pesquisa e as músicas relacionadas, separando origem direta, álbum e artista. Prepare destinos, tratamento automático/sugestão/ignorar e condições de idioma; **Salvar rascunho** conserva essa preparação e **Simular impacto** compara os resultados localmente, sem ativar critérios ou alterar o catálogo. Voltar da simulação preserva o formulário ainda não salvo. A página e os rascunhos ficam disponíveis durante a coleta. Decisões fixadas ou manuais são preservadas; faixas sem idioma definido são identificadas na prévia. A aplicação de novos critérios ao catálogo permanece uma etapa posterior.

A família **Metal → Rock** já está ativa por definição sua: `metal`, `heavy metal`, `nu metal`, `alternative metal`, `black metal`, `speed metal`, `metal rock` e `rock metal`, incluindo variações de separadores como `heavy-metal` e `rock/metal`. Tags diretas verificadas do Last.fm direcionam para Rock internacional em inglês ou Rock nacional em português brasileiro; idioma incerto continua em revisão. Tags de álbum/artista só sugerem. Na ficha de uma dessas tags, **Catalogar família Metal** usa os dados salvos da família inteira, preserva decisões fixadas/manuais e não faz novas consultas. Nenhum gênero ou playlist Metal é criado.

HTTP 401, 403, 418 ou uma verificação de acesso pausam a fonte. HTTP 429 respeita Retry-After e o limite por música. HTTP 406 marca apenas aquela página como recusada: a URL não é repetida na sessão. A consulta ainda tenta as próximas origens de tags, dentro do orçamento de três falhas por música; se não obtiver tags, registra a recusa e segue para a próxima música. Recusas já conhecidas em cache não geram novas requisições. Falhas de músicas diferentes não são acumuladas para pausar a fonte. Não há resolução automática de CAPTCHA, ocultação da automação, rotação de identidade ou tentativa de ignorar um bloqueio. Não há garantia de cobertura ou funcionamento contínuo. As [regras do site](https://www.last.fm/legal/terms) e o [robots.txt](https://www.last.fm/robots.txt) se aplicam ao acesso público.

Bloqueio de firewall é exibido como **Site bloqueou a consulta**, separado de erro de chave ou autorização. Ausência do cabeçalho em um HTML diferente é tratada como resposta incompatível; páginas de verificação são tratadas como bloqueio de acesso. O adaptador conserva durante a sessão um cache em memória de até 512 páginas validadas durante a execução, reaproveitando o DOM mínimo e revalidando a identidade antes de usar suas tags em outra gravação. Não cria tags nem converte uma resposta bloqueada em ausência de correspondência.

O Docker instala Chromium durante o build e usa o canal padrão do Playwright, independentemente da seleção de Chrome local. A execução exige que o ambiente ofereça suporte ao sandbox do Chromium. A imagem precisa ser reconstruída após atualizar as dependências.

O leitor reutiliza uma única aba durante a sessão, além do cache de páginas verificadas. As filas do Last.fm e Discogs agrupam artista e álbum para reaproveitar as consultas de contexto enquanto estão no cache; isso não atribui gêneros a artistas. Os eventos são agrupados em checkpoints no banco a cada meio segundo, com gravação imediata ao parar ou concluir, e a tela recebe o estado atual da memória. O progresso não regrava valores idênticos enquanto aguarda uma resposta. As evidências de cada consulta continuam sendo salvas individualmente.

## ListenBrainz e Discogs

Em **Análise**, as duas fontes têm seleção, progresso por faixa, parada independente e diagnóstico. Selecionar ListenBrainz inclui MusicBrainz para verificar a identidade da gravação. A consulta em lote usa somente tags da gravação; tags de artistas e de álbuns não entram como gênero da faixa. As duas fontes usam a mesma base e não contam como confirmações independentes. Uma requisição compartilhada é contabilizada uma única vez no histórico do lote.

Discogs pesquisa até cinco edições de um álbum por crédito principal, verifica título da faixa, créditos, versão e duração quando disponível, e só aceita contexto quando as edições correspondentes concordam nos estilos. Dados do álbum podem sugerir gêneros para revisão, mas nunca aceitam automaticamente uma classificação nem alimentam critérios da calibração. As confirmações manuais são preservadas. Ao adicionar novas fontes, uma faixa já classificada também pode ser consultada se faltar evidência dessas fontes.

O token Discogs é enviado somente ao servidor Discogs, no cabeçalho de autorização. Não aparece no navegador, nos logs ou no histórico de consultas. O aplicativo não conserva imagens ou dados de marketplace desse serviço. Os dados Discogs expirados ficam ocultos na revisão até atualização; as demais fontes mantêm suas próprias regras de cache. A disponibilidade de estilos depende da cobertura dos catálogos e não garante substituição completa do Last.fm.

This application uses Discogs’ API but is not affiliated with, sponsored or endorsed by Discogs. ‘Discogs’ is a trademark of Zink Media, LLC.

## Fluxo de trabalho

A lateral reúne **Visão geral**, **Análise**, **Playlists** e **Configurações**.

Dentro de **Análise**, siga as etapas:

1. **Biblioteca**: selecione algumas playlists, curtidas ou toda a biblioteca.
2. **Coleta**: busque tags, idiomas e datas. Consultas concluídas são reutilizadas; os gêneros existentes são preservados.
3. **Idiomas**: resolva as pendências e confirme variantes quando necessário.
4. **Calibração**: registre suas referências e avalie os critérios.
5. **Classificação**: aplique os critérios aos dados salvos, em uma seleção ou no catálogo completo, sem novas consultas.
6. **Revisão**: confira os casos pendentes e confirme suas decisões.

O menu **Ferramentas de apoio** reúne **Dados das músicas**, **Tags do Last.fm** e **Confirmações**. A entrada de Análise mostra o resumo do catálogo, uma próxima ação sugerida e a situação da última sessão. Fontes, opções de coleta, logs e diagnóstico ficam recolhidos até serem necessários. Last.fm, LRCLIB e MusicBrainz são as fontes principais; ListenBrainz e Discogs são complementares. A escolha das fontes é salva para as próximas coletas. As rotas anteriores continuam acessíveis. Confirmar português brasileiro altera somente o idioma; a classificação dos gêneros fica na etapa própria.

Em **Playlists**, ficam a montagem das playlists, **Gêneros** e **Limpar curtidas**. Gravações no Spotify continuam dependendo das prévias e confirmações existentes.

## Como funciona a classificação

### Pesquisa de idiomas com a conta ChatGPT

Antes do LLM, use **Buscar fontes diretas · sem usar cota** para conferir letras originais no Vagalume por scraping. O endereço é construído com título e crédito principal somente para localizar a página; o idioma vem dos dados efetivamente conferidos, com a regra de título e artista principal e a análise do texto original. Essa etapa não precisa de ChatGPT conectado. Resultados concluídos, inclusive negativos, ficam salvos sem vencimento e aparecem como Vagalume na ficha da faixa. As consultas e evidências anteriores do Codex são preservadas; páginas já verificadas pelo pesquisador podem ser reaproveitadas sem nova requisição.

Em **Idiomas → Pesquisar idiomas com ChatGPT**, clique em **Conectar minha conta ChatGPT**. A aplicação mostra um código e o link oficial de autorização. Conclua o login no ChatGPT e volte à aplicação; a conexão é reconhecida automaticamente. Se necessário, habilite a autorização por código nas configurações de segurança da conta. Não forneça senha, token ou API key à GenreFi.

Após conectar, escolha um modelo e um nível de raciocínio disponíveis na sua conta, e pesquise 10, 50 ou todas as faixas pendentes. A etapa usa a cota do seu plano e pausa ao receber um erro de limite. Não compra créditos, não contrata uma API e não alterna para cobrança de API. Os limites e eventual uso de créditos já habilitado na própria conta continuam sujeitos às configurações do ChatGPT.

O Codex local precisa estar instalado (`GENREFI_CODEX_BINARY`, padrão `codex`); a imagem Docker já o inclui. A conexão da GenreFi fica em `data/codex-account`, com acesso restrito, separada do Codex desktop. Esse diretório contém credenciais: não compartilhe, exporte ou versione seu conteúdo. **Desconectar ChatGPT** encerra somente essa conexão. A conexão Spotify é independente. O servidor de autorização usa stdio, sem expor uma porta adicional.

O pesquisador usa primeiro LRCLIB, Letras, Vagalume e SongLyrics. Se a evidência continuar insuficiente, abre uma **pesquisa web ampliada**, sem restringir os resultados a esses quatro domínios. O navegador do modelo tenta a página de resultados do Google quando acessível e pode usar a busca hospedada do Codex; não há uma API Google configurada nem garantia de qual buscador hospedado atenderá a consulta. Páginas de busca não são usadas como prova de idioma. Musixmatch e fontes que exigem pagamento continuam excluídos.

Sua regra pessoal permite correspondência por **título da música e artista principal**, desconsiderando participações e rótulos comuns de edição, ao vivo, remix ou remasterização. Versões instrumentais não herdam automaticamente a letra de versões vocais. Correspondências flexíveis ficam indicadas como regra pessoal, com fonte e método; decisões manuais e idiomas já registrados são preservados. Título, país, artista, gênero e idioma da interface não definem o idioma: a letra original ou um metadado explícito da música são analisados.

A aplicação lê fontes públicas respeitando bloqueios e robots.txt. Leitores estruturados usam metadados e blocos reconhecidos de letras. Em outros formatos, o LLM seleciona **índices de trechos existentes no documento** e os nomes do título e artista copiados dos cabeçalhos. A aplicação confere a identidade e os índices e analisa localmente o texto selecionado. O modelo não pode fornecer uma letra inventada para preencher idioma. Páginas traduzidas, menus, publicidade, áudio e vídeo não são usados como letra original. Endereços internos e privados são bloqueados.

Letras e respostas brutas ficam somente em memória, inclusive durante a seleção de trechos. Guardamos idioma, fonte, método, índices e assinaturas do conteúdo, modelo e versões do procedimento. O Codex usa sessões efêmeras e ferramentas limitadas à tarefa. Cada descoberta e página conferida é salva separadamente para permitir parar e retomar sem repetir etapas concluídas. Resultados não vencem por idade; mudanças explícitas de estratégia abrem apenas o trabalho novo. As antigas buscas inconclusivas nos quatro domínios são aproveitadas como primeira etapa concluída e seguem para a nova pesquisa ampliada. Gêneros, arquivos locais e playlists Spotify permanecem preservados.

Em **Análise** você acompanha a faixa atual, eventos de pesquisa e conferência, pode parar a execução ou a fonte e retomar o que faltar. A cobertura depende de encontrar fontes verificáveis; nenhuma sugestão sem evidência é convertida em certeza.

A coleta iniciada pelas telas de sincronização e análise atualiza idiomas, datas e evidências, sem atribuir novos gêneros. A etapa **Classificação** usa os dados salvos e fixa as decisões suficientes; pendências ficam para revisão. As chamadas anteriores do serviço sem o modo de coleta separado mantêm compatibilidade com o comportamento anterior. Uma ação explícita de classificação pode usar os dados já disponíveis, preservando decisões fixadas e manuais.

A revisão individual e a confirmação de idioma em lote podem ocorrer durante a análise, com transações locais serializadas. Decisões confirmadas não são sobrescritas por respostas posteriores. Formulários individuais detectam outra revisão manual e pedem atualização. Prévias de português dependem dos dados das faixas selecionadas e da taxonomia; a coleta em outras músicas não as invalida. Importação de metadados, restauração, edição de regras e gravações no Spotify continuam exigindo uma janela exclusiva.

O filtro **Motivo da revisão** separa idioma/variante incerta, classificações conflitantes, contexto de álbum/artista e dados ou regras insuficientes. Seleção de todas as páginas e CSV conservam esse filtro. O progresso da sessão continua contando fontes encerradas; os totais de classificação podem avançar antes dele.

O perfil inicial contém 22 gêneros principais e 15 subgêneros. Os rótulos pertencem à gravação específica. Um subgênero herda apenas seu pai dominante para participação nas playlists.

O motor compara informações específicas da faixa com os idiomas, termos equivalentes e relações configuradas em **Gêneros**. A descrição editorial serve como referência de revisão. As regras executáveis são os campos explícitos do perfil.

Uma fonte específica pode sustentar a aceitação automática. Identidade incerta, estilos concorrentes e idioma insuficientemente identificado produzem sugestões para revisão. A cobertura real depende das informações encontradas nas fontes.

O idioma pode ser definido por metadados e tags diretas da gravação, sem áudio nem letra. Como alternativa opcional, o detector local analisa a letra consultada no LRCLIB e identifica português de forma geral. O catálogo permite definir o idioma em várias faixas selecionadas e reavaliar as evidências salvas. As classificações já confirmadas ficam preservadas.

As letras ficam na memória da consulta. O banco conserva o idioma, contagens por idioma e a referência do registro, além de tags, datas e evidências dos demais provedores. Os resultados por fonte e por faixa são atualizados em novas consultas; resultados concluídos de todas as fontes, inclusive Discogs e respostas sem correspondência, são reutilizados enquanto corresponderem à identidade da gravação, sem vencimento por tempo. Falhas e consultas ausentes continuam pendentes; a opção de consultar novamente permite atualização explícita. Alterar o álbum invalida o contexto Discogs. Uma dependência ausente no MusicBrainz não impede uma nova tentativa no ListenBrainz. Os limites de serviço e `Retry-After` são respeitados.

Novos critérios são propostos a partir das referências revisadas em **Calibração** e exigem avaliação separada antes da aprovação. A tela de impacto mostra o efeito previsto e a comparação entre os critérios atuais e o candidato. A referência editorial da Novabrasil pode ser registrada por URL na revisão de uma faixa.

As referências fornecidas durante o planejamento ficam em `app/taxonomy.py`. As duas faixas identificadas por URI preservam a confirmação explícita do usuário. As referências textuais por título e artista geram uma sugestão para confirmar a gravação encontrada no catálogo.

O sistema apresenta o total classificado e o resultado entre as músicas automáticas revisadas. Esses números permitem acompanhar sua experiência com o catálogo.

## Resumo da sessão completa

Ao concluir uma importação/análise, o sistema publica **Ver resumo dos resultados** na tela Análise. O relatório reúne seleção e músicas processadas, classificações e pendências, requisições efetivas, evidências reaproveitadas, falhas e respostas por fonte. Tags de gravação são separadas do contexto de álbum e artista; ausência de resposta não cria tags. Os números de evidência válida incluem os dados anteriores reutilizados e são calculados no instante da geração. Títulos, artistas, letras e credenciais não são copiados para o resumo agregado. Desconectar e apagar os dados também apaga os relatórios.

## Diagnóstico e revisão de idioma

Em **Análise → Diagnóstico das fontes → Verificar fontes**, selecione os provedores. A operação consulta uma única gravação real por fonte, podendo fazer tentativas limitadas; não muda evidências nem classificações. O status salvo distingue configuração incompleta, autorização rejeitada, limite, indisponibilidade, resposta incompatível, correspondência e ausência de correspondência. Recarregue após concluir. A revisão de uma faixa mostra as últimas 30 consultas, com data, duração, número de requisições, HTTP e código da fonte quando disponíveis. Uma resposta incompatível informa se recebemos HTML, lista JSON ou outro conteúdo, sem registrar o corpo da resposta. Falhas antigas migradas não recebem códigos inventados.

Falhas e ausência de nova correspondência preservam a última evidência positiva. O motor só a utiliza enquanto estiver válida, sem vencimento para resultados positivos dos provedores externos, desde que a identidade da gravação continue a mesma. Fontes com falha geral de configuração, autorização ou verificação de acesso podem ser pausadas naquela sessão. A interface separa consultas concluídas, dados reutilizados, faixas sem consulta e falhas; progresso zerado indica uma nova sessão, sem descartar o cache anterior. O limite é de até três falhas por música e fonte, compartilhado entre todas as etapas de consulta dessa música. Após esgotar o limite, ela permanece pendente nessa fonte e a coleta segue para a próxima. Falhas de músicas diferentes nunca se acumulam para interromper a fonte. O cliente aceita `Retry-After` tanto em segundos quanto como data HTTP. No MusicBrainz, retentativas aguardam pelo menos 10 e depois 20 segundos. Depois da terceira falha, o intervalo de recuperação de pelo menos 40 segundos também se aplica à próxima música, sem bloquear as outras fontes. `Retry-After` prevalece quando for maior; mesmo a última resposta com erro mantém essa espera. Erros de parâmetros HTTP 400 não são repetidos; passam à próxima música. O cliente distingue HTTP 503 com mensagem explícita de limite de frequência de uma indisponibilidade genérica. O intervalo entre consultas aumenta progressivamente até dez segundos após falhas e volta gradualmente ao normal depois de respostas válidas. Problemas gerais de configuração/autorização ou verificação de acesso ainda podem pausar apenas a fonte afetada. Limites de acesso são aguardados conforme Retry-After. É possível retomar posteriormente.

Em **Músicas → Confirmar português brasileiro em lote**, selecione faixas ou toda a fila de português com variante incerta. Confira a prévia e confirme. Faixas sem idioma identificado e classificações manuais ficam fora dessa fila. A confirmação altera somente o idioma; gênero, datas e decisões de catalogação permanecem preservados. A prévia expira em 30 minutos e fica inválida se o catálogo mudar.

## Calibração com suas referências

1. Abra **Calibração** e selecione 50 gravações do catálogo. Referências fixas do projeto não participam da medição. São necessárias ao menos 50 gravações elegíveis.
2. Confira as cinco páginas e substitua entradas, se necessário, pela URI de outra gravação importada. Depois confirme a composição e inicie a revisão.
3. Defina gênero ou subgênero e idioma para cada gravação. Os rótulos ficam na amostra; classificações do catálogo permanecem preservadas. É possível corrigir os rótulos mais tarde, invalidando avaliações anteriores.
4. Depois das 50 revisões, use **Propor critérios das 30 referências**. Um termo precisa aparecer em pelo menos duas gravações, com créditos principais distintos e sem classificações conflitantes nas referências. Nomes de artistas não viram critérios de gênero.
5. Compare cada candidato nas **20 faixas de validação**. Elas não geram os critérios. A comparação ignora os rótulos e idiomas manuais ao predizer; não modifica as gravações do catálogo.
6. Confira cobertura, abstenções, erros e acertos de gênero principal, subgênero e idioma, com seus denominadores. Só há elegibilidade para aprovação com suporte nas referências, pelo menos uma classificação automática e zero erros conhecidos na validação. Isso descreve a amostra e não garante a precisão nas demais músicas.
7. A aprovação exige sua ação na tela de impacto e uma avaliação atual, válida por 30 minutos. Mudanças no catálogo, nos perfis ou nos rótulos exigem nova avaliação. Sem aprovação, os critérios atuais continuam ativos. Critérios aprovados entram na próxima análise; decisões manuais não são sobrescritas.

A migração do esquema 1 para 2 faz backup antes de adicionar histórico e calibração. Backups da versão 1 continuam restauráveis e são migrados durante a restauração. Faça a atualização com a aplicação ociosa e reinicie o processo para carregar o novo código.

## Painéis e animações

Os anéis de contagem exibem os totais da conta; os de progresso indicam a proporção sobre um total explícito. Idiomas e catalogação consideram apenas faixas Spotify importadas, separando arquivos locais. A aba Biblioteca usa o total de músicas únicas do catálogo, e seus indicadores podem se sobrepor. Valores remotos ainda não consultados aparecem como “—”. Os números acompanham a execução sem abrir novas consultas externas. A antiga URL `/?tab=statistics` continua válida e abre a aba Análise.

É possível buscar gêneros e subgêneros sem acentos e filtrar as categorias que já possuem músicas. A **Biblioteca** mostra as capas retornadas pelo Spotify e o cartão de coração das músicas curtidas. As playlists inteligentes têm capas vetoriais geradas localmente, busca por nome e filtros de regras ativas, pendentes e pausadas.

Ondas pontilhadas, entradas suaves e contadores animados tomam como referência visual o [Sortify](https://www.sortify.fr/pt), conservando a marca, as fontes e as cores Vértice. O botão **Pausar animações** conserva sua preferência neste navegador. A preferência do sistema por movimento reduzido é respeitada. As animações decorativas param quando a aba fica oculta; os indicadores continuam disponíveis sem animações.

## Spotify e dados pessoais

- As gravações no Spotify ficam atrás da confirmação de uma prévia, protegida contra alterações do catálogo ou das playlists desde a preparação.
- O aplicativo cria playlists com `public=false`. Essa configuração mantém a seleção fora do perfil público. O controle de acesso é ajustado no cliente Spotify.
- Playlists gerenciadas retornam às regras e à ordem configuradas em cada sincronização. Mudanças permanentes devem ser feitas nos critérios do painel.
- Datas de curtidas são consultadas ao vivo na limpeza. Uma futura curtida de uma música retirada receberá uma nova data no Spotify.
- Backups contêm dados pessoais do catálogo. Você pode baixá-los e restaurá-los nas configurações. São conservadas as dez cópias mais recentes.
- O fluxo **Desconectar e apagar dados** exclui credenciais, catálogo da conta, evidências e backups locais, conservando apenas os perfis de gêneros. Ele pede uma confirmação digitada.
- O aplicativo envia título, artista, álbum, duração e identificadores necessários aos serviços de enriquecimento. O motor musical utiliza regras locais explicáveis. Metadados Spotify ficam fora de entradas de modelos de IA.

Fontes e referências oficiais: [Spotify Developer Policy](https://developer.spotify.com/policy), [Playlists](https://developer.spotify.com/documentation/web-api/concepts/playlists), [MusicBrainz](https://musicbrainz.org/doc/About/Data_License), [ListenBrainz](https://listenbrainz.readthedocs.io/en/latest/users/api/metadata.html), [Discogs](https://support.discogs.com/hc/en-us/articles/360009334593-API-Terms-of-Use), [Last.fm](https://www.last.fm/api/tos) e [LRCLIB](https://lrclib.net/docs).

## Desenvolvimento

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-dev.txt
python -m app
```

```sh
python -m pytest -q
node --check app/static/app.js
node --check app/static/dashboard.mjs
node --check app/static/workflow.mjs
node --check app/static/modal.mjs
node --test tests/presentation.test.mjs
```

O Python local precisa ser compatível com as dependências. A imagem Docker usa Python 3.13. O servidor utiliza um processo, com uma operação pesada por vez e progresso persistido. As rotas de leitura continuam disponíveis durante o processamento.

Os módulos são organizados por responsabilidade. Comece por [especificação](docs/spec.md), [arquitetura](docs/architecture.md), `app/taxonomy.py` para os perfis iniciais e `app/domain.py` para regras e elegibilidade. As edições feitas pelo painel são preservadas no banco nas próximas inicializações.

## Validação

As verificações locais conferem a inicialização real com catálogo vazio, os perfis de gênero, as páginas, a configuração da callback e a proteção dos formulários. Os filtros JavaScript têm verificações independentes dos serviços. Consultas e gravações no Spotify utilizam o cliente real, após autorização da conta pelo painel.

A conexão e as gravações em uma conta real precisam ser verificadas pelo usuário através dos fluxos de autorização e confirmação do painel. Os direitos sobre o conteúdo dos serviços consultados permanecem sujeitos aos respectivos termos.


Ao desconectar o Spotify, todos os dados locais da conta são apagados: perfil, origens, faixas, evidências, decisões, calibrações, histórico, regras de playlists e backups. A dashboard retorna a zero. Ao iniciar sem autorização, o aplicativo também limpa dados antigos da conta. Credenciais do aplicativo no `.env`, identidade visual e perfis de gêneros são configurações, não dados fictícios de biblioteca.

## Consultas, metadados e seleção global

Resultados positivos de um provedor são reutilizados sem nova consulta por prazo. A identidade inclui URI, título, créditos, ISRC e duração; alterações nesses dados invalidam o resultado daquele provedor. Uma falha posterior não apaga evidências válidas anteriores. O campo de nova consulta continua disponível para atualização explícita. Respostas antigas sem correspondência são reavaliadas uma vez para aproveitar as novas buscas.

MusicBrainz consulta o ISRC diretamente no endpoint oficial `/ws/2/isrc/<ISRC>`, incluindo créditos e tags da gravação na mesma resposta (`inc=artists+tags+work-rels`); os gêneros MusicBrainz fazem parte dessas tags. Quando encontra uma correspondência segura, dispensa a pesquisa textual e a segunda consulta de detalhes. Na ausência de correspondência, pesquisa título e crédito principal e consulta os detalhes da gravação identificada. Título, créditos, versão e duração continuam sendo conferidos. O [lookup por ISRC](https://musicbrainz.org/doc/MusicBrainz_API#Non-MBID_Lookups) não altera o limite de frequência do serviço. LRCLIB tenta o registro exato e depois pesquisa alternativas, sempre conferindo créditos, versão e duração; letras divergentes não são escolhidas arbitrariamente. Last.fm continua dependendo das permissões e da assinatura exigida pelo provedor.

A importação completa dados ausentes em lotes de até 50 faixas no Spotify. Valores ausentes ou nulos não substituem campos já conhecidos. Capas de álbuns são exibidas no catálogo e nas listas das origens; a ausência de capa usa um símbolo neutro. Gênero e idioma manuais continuam preservados.

**Selecionar todas as playlists** inclui todas as disponíveis na importação, inclusive fora da busca da tela. A seleção das curtidas é independente; **Selecionar tudo** também inclui curtidas. Uma playlist rejeitada com 403 ou ausente com 404 é informada no resumo e não impede a leitura das demais; seus vínculos anteriores permanecem intactos.

A dashboard distingue faixas únicas por URI, presenças nas origens, faixas compartilhadas e repetições. Possíveis duplicatas são URIs distintas com o mesmo ISRC e tipo de versão; não são unidas ou apagadas. Esses indicadores cobrem o catálogo importado, enquanto curtidas e playlists da conta usam a última atualização do perfil.

A retomada conta apenas músicas com alguma consulta efetivamente pendente. Músicas com todas as fontes concluídas ficam fora da fila remota, mesmo que ainda precisem de revisão de gênero. Catalogar com dados salvos continua sendo uma ação local independente. ListenBrainz não faz POST para faixas sem MBID verificado e não repete registros de dependência ausente já conhecidos. MusicBrainz não oferece leitura em lote por POST; chamadas GET idênticas reaproveitam respostas na execução, com verificação de cada faixa e limite de uma chamada por segundo preservados.

## Identificação de idiomas

Em **Visão geral → Resolver idiomas**, **Definir idiomas com dados salvos** combina metadados confiáveis e tags diretas da gravação. Por regra pessoal, `brazilian`, `brazil`, `brasil` e variações brasileiras explícitas preenchem português brasileiro quando não há outro idioma confiável; português genérico com essa evidência também recebe a variante brasileira. Tags de artista ou álbum não se aplicam. Idiomas manuais e idiomas estrangeiros confiáveis têm prioridade. A origem da decisão aparece na ficha da faixa.

**Consultar metadados pendentes** busca o idioma das obras ligadas às gravações MusicBrainz já verificadas, sem áudio nem texto da letra. Traduções e obras divergentes ou incompletas não produzem uma confirmação automática. Consultas concluídas, inclusive sem idioma, ficam versionadas e não são repetidas. As consultas normais de MusicBrainz também passam a incluir esses metadados na mesma resposta. As ações de idioma são independentes da catalogação de gêneros: preservam gênero, datas e status de classificação, inclusive quando o idioma identificado exige uma revisão de gênero posterior. Confirmações e idiomas manuais são preservados. As execuções comuns continuam restaurando decisões fixas.

A fila mostra as músicas sem idioma dominante, permite conferir fontes por pop-up e confirmar idioma em lote. As opções de LRCLIB ficam em uma seção fechada e opcional. O detector local `lyrics-3` usa o modo completo do Lingua, remove marcações LRC e exige pelo menos 40 palavras e 10 palavras distintas. Analisa blocos de aproximadamente 40 palavras, com pontuação interna mínima de 0,95 e distância de 0,20 para o segundo idioma. A decisão usa maioria absoluta das palavras desses blocos, incluindo palavras de blocos inconclusivos no denominador. Mistura sem maioria, letra curta ou vocabulário insuficiente permanece em revisão; isso não é indicação de instrumental. As medidas internas do modelo não representam acurácia validada por uma pessoa.

**Reprocessar pendentes** consulta somente LRCLIB por IDs já identificados, conferindo novamente título, artistas, versão e duração antes de analisar a letra. A versão salva impede repetir o reprocessamento concluído. Gêneros fixados, confirmações e idiomas manuais ficam preservados. Decisões automáticas com idioma indefinido também entram na correção; cada faixa concluída atualiza somente seu idioma, sem precisar aplicar os dados salvos novamente. Letras continuam somente em memória. **Buscar letras pendentes** tenta uma consulta alternativa por título/crédito normalizados para respostas antigas sem correspondência; não repete as buscas anteriores e conserva também o novo resultado negativo (`lyrics-search-4`). A versão 4 acrescenta a busca somente pelo título, mantendo a validação de créditos, versão e duração. Para respostas negativas já concluídas na versão 3, executa somente essa estratégia nova. Duração ausente no resultado não é aceita quando a faixa tem duração conhecida. As duas ações têm lotes de 50 ou toda a fila e usam os controles de parada da tela Análise. **Retomar última seleção** reconhece o tipo da tarefa e seleciona somente itens ainda não atualizados, sem consultar as outras fontes.

Letras não são obrigatórias. Não há garantia de identificar 100% da biblioteca automaticamente: metadados ausentes, versões ambíguas e equilíbrio real de idiomas continuam explícitos. Português detectado não é convertido em variante brasileira apenas pelo país do artista. Para aplicar decisões com segurança, há uma fila de confirmação da variante em lote.

Ao **Categorizar com dados salvos**, o sistema também reaproveita idiomas de registros LRCLIB já verificados para a mesma gravação em outras URIs. Exige ISRC válido coincidente, título/versão, créditos completos em ambos os sentidos e duração compatível. Fontes com idiomas divergentes e decisões manuais ficam fora. O registro conserva a data original e informa reaproveitamento com zero requisições; letras e tags de gênero não são copiadas.

A tela **Idiomas** mostra o motivo de cada pendência e um resumo recolhido por causa: letra não localizada, texto insuficiente, predominância indefinida, divergências ou evidência ausente. A contagem de idiomas registrados descreve preenchimento, não confirmação manual nem garantia de precisão. Ausência de letra nunca classifica uma faixa como instrumental.


## Resolver todos os idiomas pendentes

**Arquivos locais:** serão tratados na última etapa. O usuário os adicionará manualmente às playlists de gênero, e essa escolha será considerada correta para o gênero. Suas pendências de idioma ficam separadas do objetivo atual de identificação das faixas do catálogo Spotify. A ordenação desses arquivos nas playlists será definida depois; não há uma posição final presumida.

Em **Idiomas**, use **Resolver idiomas pendentes**. O fluxo reaproveita evidências locais e gravações idênticas verificadas. Identidades MusicBrainz ausentes são buscadas em grupos de até 10 faixas, por consultas Lucene OR que retornam no máximo 100 candidatos. Cada faixa exige validação própria; respostas paginadas ou incompletas usam a busca individual. Somente as identidades encontradas precisam de consulta adicional de obra. Ausências de obra já registradas são reutilizadas. As consultas individuais de metadados e as buscas de letra no LRCLIB rodam em paralelo. Depois consulta Wikidata em lotes de até 50 identificadores musicais públicos já verificados. O Wikidata usa o endpoint oficial v2, com identificação do aplicativo e POST de formulário; não exige chave nem assinatura. Letras são temporárias, não são armazenadas, e nenhum áudio é utilizado.

O Wikidata exige vínculo por identificador MusicBrainz de gravação ou de uma única obra compatível. Na consulta ao Wikidata, busca por nome, idioma do álbum, nacionalidade do artista e título da faixa não preenchem o idioma. Traduções, performances parciais, medleys, versões instrumentais e conflitos recebem tratamento específico. A regra pessoal autorizada de tag brasileira direta continua identificada como regra pessoal. Instrumental exige informação explícita da fonte.

Uma decisão de idioma tem origem, motivo, candidatos e versão próprios, independentes do gênero. Resultados anteriores mantêm sua procedência e não são promovidos a confirmações humanas. A migração para a versão 4 do banco cria backup antes de preservar esses registros. Confirmar um idioma em lote também não recalcula gêneros.

**Parar sessão** conserva as evidências concluídas; o botão principal e **Retomar última seleção** processam somente o trabalho restante. Resultados e buscas negativas não vencem. Uma estratégia sem correspondência só volta a ser consultada quando sua versão ou identidade relevante mudar. Erros transitórios têm até três falhas por música e fonte; uma falha não interrompe as outras músicas. Rejeições gerais pausam apenas a fonte afetada. Três lotes MusicBrainz consecutivos indisponíveis, cada um após esgotar até três tentativas, também pausam somente essa fonte; as outras etapas continuam e as faixas afetadas permanecem elegíveis para retomada. A revisão manual fica temporariamente indisponível durante o fluxo completo para preservar uma execução consistente.

A tela apresenta resultados automáticos, regras pessoais, confirmações humanas, resultados anteriores preservados e pendências. O relatório mostra antes/depois, requisições por fonte, falhas, motivos das pendências e verificação de preservação de gêneros, datas e decisões manuais. Concluir a execução significa avaliar todas as faixas elegíveis; ausência de evidência continua como idioma não determinado. Pontuações do detector não equivalem a probabilidades de acerto nem garantem cobertura total. Nenhuma playlist é publicada no Spotify por esse fluxo.


### Buscar idiomas por identificadores da faixa

Em **Idiomas**, a ação principal **Buscar idiomas por identificadores** usa Spotify ID, ISRC e identificadores MusicBrainz já verificados e salvos. Essa etapa consulta somente o Wikidata, sem novas chamadas ao MusicBrainz, sem letras e sem áudio. Os arquivos locais ficam separados desta etapa; os totais da página consideram o catálogo Spotify e informam os arquivos locais à parte.

As consultas agrupam até 50 identificadores e mantêm os valores dentro de cada alternativa SPARQL para evitar resultados vazios por variáveis fora de escopo. As consultas anteriores de MusicBrainz usam a versão corrigida `wikidata-language-2`. Referências com qualificadores na identidade, idioma restrito a uma parte, vários idiomas ou valores incompatíveis não geram atribuição automática. A ausência de dados continua pendente.

As novas evidências ficam em `wikidata_direct`, preservando as evidências anteriores. Respostas negativas também ficam versionadas e vinculadas aos IDs consultados, sem vencimento por tempo. Parar e retomar conserva os lotes concluídos; mudar um identificador ou uma versão de busca reabre somente o trabalho correspondente. O progresso mostra todas as faixas do lote e o relatório contabiliza cada requisição compartilhada uma única vez. Confirmações de idioma em lote feitas nesta página também excluem os arquivos locais.

### Inferência opcional pelo título

Na coleta e na pesquisa de idiomas, a opção **Última etapa: inferir idioma pelo título** começa desmarcada. A tela informa o limite de músicas potencialmente atendidas e quantas já concluíram as buscas; o resumo registra a quantidade efetivamente aplicada.

Esta regra pessoal tenta primeiro o detector local: português no título vira `pt-BR` e inglês vira `en`. Com a conta ChatGPT conectada, títulos ainda não resolvidos podem ser interpretados em lotes de até 50 usando a cota dessa conta, sem novas compras de créditos. O modelo recebe somente o texto do título, sem pesquisar artistas ou músicas, e pode identificar outros idiomas suportados. Resultados positivos e negativos ficam em cache permanente e versionado. A origem fica explícita na ficha da música: é inferência pelo texto, não confirmação pela letra. Títulos de uma palavra são elegíveis. Nomes e expressões ambíguas continuam pendentes; a indicação explícita “Instrumental” permite `zxx`. Inferências anteriores permanecem válidas; idiomas conhecidos não são substituídos.

São elegíveis faixas sem idioma e sem conflito após consultas concluídas ou com erro de consulta. Com a opção marcada, uma falha na fila aciona a inferência local pelo título antes da próxima música; a origem indica “após erro na consulta” e a falha permanece registrada. O limite aprovado é cumulativo na sessão. Uma cota esgotada ainda pausa novas chamadas ao ChatGPT, e parar a sessão interrompe também o fallback. Consultas não realizadas, sem falha registrada, continuam pendentes. Idiomas conhecidos, confirmações manuais e arquivos locais são preservados. A regra não altera gêneros nem playlists no Spotify.

### Resolver pendências difíceis de idioma

A ação **Resolver pendências difíceis**, em Análise → Idiomas, faz uma passagem finita pelas faixas pendentes. Primeiro consulta o índice público independente `spotify.checkleaked.cc`: só aceita idioma explicitamente declarado com Spotify ID, título e ISRC correspondentes. Isso não é um campo de idioma da API do Spotify. O site pode não ter dados ou estar indisponível; erros não viram confirmação, e três falhas da mesma identidade encerram suas tentativas nesse índice. Respostas completas, inclusive negativas, não vencem por tempo.

A revisão semântica de letras usa a conta ChatGPT conectada e calcula a predominância com contagens de palavras. Vocalizações são separadas e as palavras incertas precisam ser insuficientes para inverter a liderança. Não se exige maioria absoluta de 50%. Letras permanecem somente em memória; persistimos hashes, contagens e procedência. Depois são verificadas novas fontes públicas, respeitando bloqueios, identidade e limites de consulta. Quota ou autorização interrompidas não são apresentadas como execução concluída.

Como último recurso, a regra pessoal do cantor principal pode usar um perfil previamente documentado de seu idioma habitual de canto, salvo por `app.artist_language.save_vocal_profile`. Ela usa o artista principal, não os convidados, e não deduz idioma de nacionalidade. O resultado fica como **Regra pessoal**, com fonte e fundamento visíveis, preservando a evidência de mistura da letra. Perfis não são inventados pelo modelo. Gêneros não são atribuídos a artistas por essa regra. Faixas ainda sem base suficiente permanecem para confirmação manual em lote.

O MusicBrainz compartilha um limitador de **uma requisição por segundo** entre os workers de cada instância do aplicativo, incluindo consultas por ISRC, buscas em lote, obras e novas tentativas. Respostas 503 continuam sujeitas a recuo progressivo e `Retry-After`; o limite não garante disponibilidade do servidor nem controla outros aplicativos usando o mesmo IP.

### Fluxo completo de checagem de idiomas

O botão **Buscar idiomas** inicia uma execução exclusiva de idiomas, sem reclassificar gêneros nem publicar playlists. Cada música segue para a próxima etapa somente se continuar pendente:

1. Reutilizar evidências salvas e idiomas de gravações idênticas verificadas.
2. LRCLIB: idioma pelo texto original ou indicação explícita de instrumental.
3. Genius: a API localiza e registra um candidato; o scraping confere o texto na mesma etapa. Metadado isolado não preenche idioma.
4. Vagalume: outra fonte de letra original para as pendências.
5. MusicBrainz com identidades já disponíveis e Wikidata por identificadores.
6. Pesquisa e revisão com ChatGPT, quando conectado, com conferência das fontes.
7. Regra pessoal documentada do cantor principal.
8. Inferência opcional pelo título, sempre por último.

A avaliação dos mecanismos, limites da comparação de 500 músicas e critérios de decisão estão em [Fluxo de idiomas](docs/language-flow.md). A interface separa etapas encerradas de idiomas encontrados, mostra a faixa atual e mantém ferramentas isoladas em uma área avançada.

O índice público experimental por Spotify ID permanece nas ferramentas avançadas, fora do fluxo principal. As ações isoladas também ficam disponíveis como diagnóstico. Parar toda a execução impede novas etapas; pausar uma fonte preserva as etapas já concluídas e permite avaliar as demais. O relatório registra situação, quantidade resolvida e pendências após cada etapa. Fontes não configuradas são identificadas, sem simular consultas.

**Cobertura histórica de cada fonte isolada** compara as evidências já salvas no catálogo Spotify, excluindo arquivos locais, confirmações manuais, inferências pelo título e combinações de fontes diferentes. Conta uma música como identificada somente se aquela fonte, isolada, fornece um código de idioma utilizável. Inclui os idiomas salvos por versões anteriores dos detectores e não mede acurácia: fontes consultadas apenas nos casos difíceis têm uma amostra diferente das fontes consultadas em toda a biblioteca. O auditor também calcula separadamente quantos resultados são compatíveis com as regras atuais; ele não executa consultas externas nem altera o catálogo.


O menu **Análise** abre um fluxo guiado: **Músicas → Enriquecer → Idiomas → Gêneros → Calibrar → Classificar → Revisar**, terminando em **Gerar playlists**. Use Voltar e Próximo; navegar não inicia consultas. Na Biblioteca, confira a seleção antes de importar. Só depois inicie a busca de dados na etapa Enriquecer. É possível continuar explicitamente com todo o catálogo já importado. A seleção acompanha a busca principal de idiomas, a amostra de calibração e a classificação/revisão; dados concluídos permanecem salvos. Nas opções de enriquecimento, a tabela de serviços mostra tempos observados no histórico local, sem novas chamadas externas.


Na etapa final **Preparar playlists**, selecione os gêneros com músicas classificadas para criar rascunhos locais. A ação não publica no Spotify nem sobrescreve edições dos rascunhos existentes. Abra cada rascunho para ajustar a ordenação e conferir a montagem; publique só depois da prévia. O repertório fica limitado à seleção da análise, visível no editor. **Usar todo o catálogo** remove explicitamente esse limite. O menu **Análise** retoma a última etapa visitada, e cada etapa mostra a seleção em uso.


Na seleção de playlists da Análise, o filtro **Pessoais e curtidas / Externas / Todas** começa em Pessoais. O grupo é determinado pelo proprietário informado pelo Spotify, não pela visibilidade pública ou privada. Playlists externas acessíveis são permitidas e recebem aviso sobre o possível aumento de duração, sobretudo quando adicionam muitas faixas novas. A confirmação mostra as externas incluídas, e **Biblioteca toda** informa que as inclui. **Selecionar todas** marca suas playlists e curtidas; o interruptor **Incluir playlists seguidas**, desativado inicialmente, amplia esse alcance; antes da primeira seleção, ele configura **Selecionar todas**; depois, atualiza as seguidas imediatamente. No filtro Seguidas, **Selecionar seguidas** é uma ação explícita para esse grupo. A busca textual não reduz o alcance da seleção em lote. Resultados já enriquecidos continuam sendo reutilizados.

Em **Playlists e curtidas**, use o menu **Selecionar várias** para acessar **Selecionar todas**, **Limpar seleção** e o interruptor estilo iOS **Incluir seguidas**. Os filtros e a busca continuam diretamente visíveis. A seleção individual pela linha preserva as escolhas entre os filtros.

Após selecionar playlists, o interruptor **Incluir seguidas** atualiza as marcações imediatamente: desligar remove as seguidas e preserva as suas/curtidas; ligar inclui as seguidas disponíveis. Antes de iniciar a seleção, ele configura o alcance de **Selecionar todas**. Marcar ou desmarcar seguidas individualmente também atualiza o interruptor, e **Limpar seleção** zera as marcações e desativa essa inclusão.

A seleção em lote fica diretamente acima da lista, sem menu: escolha **Sem seguidas** ou **Com seguidas** e use **Selecionar todas**. **Limpar seleção** só aparece quando há playlists marcadas. Alterar o seletor após começar a seleção atualiza as seguidas imediatamente, preservando as próprias e curtidas.
