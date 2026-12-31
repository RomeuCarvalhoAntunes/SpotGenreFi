# Especificação de comportamento

## Uso e catálogo

Aplicação web pessoal em Docker, acessível pelo computador local. Cada sessão é iniciada pelo usuário. O catálogo recebe curtidas e playlists próprias, colaborativas ou externas acessíveis selecionadas, com paginação completa antes de atualizar as origens numa transação.

Uma URI representa uma entrada. Suas várias origens ficam associadas. URIs distintas permanecem separadas. A retirada de uma música das origens conserva o catálogo e as decisões.

A tela **Dados das músicas** compara os campos atuais após o enriquecimento, com grupos de colunas, seleção persistida no navegador, busca, filtros por origem, classificação, serviço, resultado e pendência e paginação de 50 faixas. O CSV inclui todas as colunas e páginas do filtro. A ficha em pop-up ou página direta informa valor e origem, dados válidos por serviço e últimas 30 consultas. Correspondência, escopo, validade do cache e falha na última tentativa são indicadores separados. Tags sem escopo explícito não aparecem como diretas; tags de álbum/artista são contexto. Dados incompatíveis com a identidade atual ficam ocultos; resultados concluídos não vencem por tempo. A leitura funciona durante a coleta, sem consultar serviços, modificar classificações ou substituir decisões fixadas. Horários são exibidos em Brasília; campos ausentes aparecem como “—”.

## Classificação

### Arquivos locais: decisão manual e última etapa

Os arquivos locais serão adicionados manualmente pelo usuário às playlists de gênero. Essa inclusão é uma decisão editorial correta sobre o gênero da faixa e deve ser preservada, sem depender de confirmação por serviços externos ou de uma classificação automática concorrente. A playlist de gênero de destino precisa estar explicitamente associada à categoria pessoal; o nome de uma playlist, isoladamente, não autoriza inventar esse vínculo.

O tratamento desses arquivos fica para a última etapa do projeto. Suas pendências de idioma ficam separadas do objetivo da etapa atual, concentrada nas faixas do catálogo Spotify. A confiança na escolha manual confirma o gênero, sem preencher automaticamente idioma, datas ou instrumentalidade.

A ordenação dos arquivos locais dentro das playlists será definida posteriormente com o usuário. Tratá-los por último no desenvolvimento não determina sua posição na playlist.

### Regras das faixas do catálogo

Os 37 perfis aprovados estão definidos em `app/taxonomy.py`. São 22 gêneros principais e 15 subgêneros. Os perfis ficam editáveis e versionados no banco. A classificação é atribuída à gravação específica; cada faixa recebe um caminho de gênero principal e subgênero opcional.

Subgêneros têm pais principais e um dominante. Funkrap tem Funk nacional e Rap nacional como pais, com Funk nacional dominante. Eletrofunk tem Funk nacional e Eletrônica nacional como pais, com Funk nacional dominante. Rock nacional herda MPB. Xote herda Forró. Piseiro/Pisadinha é principal independente. Eletronejo e Funknejo herdam Sertanejo.

As condições executáveis de cada perfil são os idiomas, termos equivalentes específicos da faixa e a hierarquia. A ficha editorial acompanha a revisão. A catalogação avalia as evidências salvas ao iniciar a coleta e a cada nova resposta, sem esperar o fim das fontes. A aceitação automática exige correspondência confiável da gravação, evidência específica e resultado único. Um serviço pode sustentar a aceitação. Divergências e informações insuficientes ficam em revisão.

O idioma predominante é obtido da letra externa, com análise local por blocos de aproximadamente 40 palavras e maioria absoluta ponderada pelo tamanho dos blocos. Blocos incertos continuam no denominador; timestamps e marcadores são removidos. O detector não fragmenta palavras soltas para inferir idiomas diferentes. Equilíbrio entre idiomas e variante regional portuguesa incerta ficam em revisão. O usuário pode confirmar idiomas em lote nas faixas ainda sem confirmação. Instrumental exige ausência de letra confirmada.

Prioridades aprovadas são Soundtrack, eletrônica instrumental e demais instrumentais. Soundtrack é identificado pelo álbum e aceita qualquer idioma em trilhas de filmes, séries e jogos. Eletrônica instrumental recebe Eletrônica internacional e pode receber Dubstep, Trance ou Dance internacional. Outras gravações sem letra recebem Instrumental.

Faixas em espanhol recebem Latina. As demais exigências de idioma e estilo estão nos perfis. MPB e Pop nacional têm referências editoriais próprias e permanecem separados. Geração e trajetória são apoio contextual. Pagode baiano fica em revisão. Modão acompanha o repertório clássico, inclusive regravações recentes, com referências e exceções sem ano rígido.

Tags ambíguas do Last.fm podem ter correspondências condicionadas ao idioma. Foi aprovada a regra pessoal para implementação posterior: tag direta e verificada `funk` com idioma `pt-BR` corresponde a Funk nacional. Sem idioma definido, a regra aguarda essa informação; `funk` em inglês ainda não possui destino pessoal aprovado. A revisão do tratamento das letras e de novas inferências de idioma permanece pausada. O idioma não resolve sozinho a escolha entre duas famílias de estilo no mesmo idioma, como Pop e Rock.

A página Tags do Last.fm lista apenas termos observados nas evidências válidas ou guardados em rascunhos pessoais, com contagens separadas de faixa, álbum e artista, pesquisa editorial e critérios existentes. Rascunhos escolhem destinos, condição de idioma e tratamento automático, sugestão ou ignorar; podem ser salvos e descartados durante a coleta e não ativam regras. Sua simulação usa somente tags Last.fm verificadas com escopo explícito da gravação; não consulta serviços externos, não identifica novos idiomas e não modifica faixas. A prévia separa decisões preservadas, idiomas pendentes/incompatíveis e resultados simulados, com faixas paginadas e acesso aos detalhes. Destinos Soundtrack e Instrumental só admitem sugestão por tag isolada. Ao desconectar, os rascunhos pessoais são apagados junto dos dados da conta.

Famílias de tags aprovadas agrupam estilos externos em gêneros pessoais existentes, sem acrescentar níveis à hierarquia. Metal está aprovado para Rock: oito termos controlados (`metal`, `heavy metal`, `nu metal`, `alternative metal`, `black metal`, `speed metal`, `metal rock`, `rock metal`) aceitam variações de caixa, acentos, espaços, hífen, barra e sublinhado. A comparação é por termo completo; nomes de artistas e descrições que apenas contenham a palavra não são inferidos. A automação desta família exige Last.fm direto, verificado e válido, e idioma elegível; contexto de álbum/artista apenas sugere. Inglês direciona a Rock internacional; português brasileiro, a Rock nacional, com MPB como pai dominante. Perfis específicos configurados por termos equivalentes prevalecem sobre o destino amplo. Prioridades de Soundtrack/Latina/instrumentais e conflitos entre gêneros continuam vigentes. Catalogar a família usa as faixas com tags diretas dessa família e conserva decisões fixadas ou manuais.

Decisões confirmadas ficam preservadas. Uma correção individual altera a faixa. Padrões encontrados nas correções podem gerar propostas de termos equivalentes, sujeitas à conferência do impacto e aprovação.

Catalogar uma seleção com os dados salvos fixa as decisões automáticas aceitas em `CatalogDecision`, com identidade da gravação e álbum, resultado, assinatura das entradas, versão do motor e revisão dos critérios. A decisão fixada não muda em novas consultas, expiração de contexto ou reinício. Alterar a identidade da gravação/álbum ou confirmar outro idioma invalida sua aplicação àquela entrada. Sugestões sem aceitação continuam acompanhando as evidências. Na coleta, a decisão é fixada ao concluir todas as fontes selecionadas sem falhas ou interrupções, evitando fixação dependente de qual resposta chegou primeiro. Recatalogação explícita usa os dados e regras atuais e preserva confirmações manuais. Critérios alterados tornam decisões automáticas antigas inelegíveis para sincronização até essa atualização.

O motor não sorteia classificações. As condições e fontes são normalizadas em uma assinatura independente da ordem de tags, perfis ou respostas e de horários de consulta. A data externa prioriza MusicBrainz; entre as demais evidências válidas, a data mais antiga, com desempate determinístico. A correção manual de data permanece prioritária. As mesmas entradas e critérios produzem o mesmo resultado; uma recatalogação intencional com entradas diferentes pode produzir outro resultado.

## Playlists

O editor visual aceita grupos todas/qualquer, inclusão e exclusão. Os filtros abrangem gênero, subgênero, idioma, intervalo inclusivo de anos, origem importada (playlist ou curtidas), presença nas curtidas, título, créditos de artista, álbum, duração em minutos e classificação automática ou confirmada. Textos ignoram acentos e maiúsculas e aceitam correspondência exata ou parcial. Operadores negativos são disponíveis. Datas e durações desconhecidas não satisfazem intervalos, nem mesmo negativos. A inclusão principal vazia significa todo o catálogo aprovado; exclusões vazias não são salvas. Categorias herdadas consideram somente o pai dominante. Filtrar por artista não atribui gênero ao artista.

O usuário escolhe quais categorias e regras viram playlists. A geração inclui somente faixas disponíveis e com classificação aceita e vigente, conservando pendências para revisão. Até três critérios distintos podem ordenar por lançamento, título, artista, álbum, duração, data da curtida ou importação, em direção crescente ou decrescente. Critérios posteriores desempatarão os anteriores e valores desconhecidos ficam no fim. A ordem padrão e as regras antigas são preservadas: lançamento mais recente primeiro. A correção manual tem prioridade, seguida da data externa da gravação e da data provisória do álbum.

Uma faixa aparece uma vez por URI. Opcionalmente, a montagem conserva apenas a primeira faixa de cada ISRC válido e tipo de versão (ao vivo, remix, acústica etc.); códigos ausentes ou inválidos não unificam faixas. A ordenação é aplicada antes da remoção de repetições e do limite opcional de 1 a 10000 músicas. O catálogo original permanece intacto.

Rascunhos podem ser salvos durante a coleta. **Conferir montagem** abre uma simulação local em pop-up sem perder o formulário, com faixas na ordem final, capas, acesso aos detalhes, duração total e contagens exclusivas dos motivos de exclusão. Ela não consulta nem altera o Spotify, pode ser recalculada enquanto o catálogo evolui e expira em 30 minutos. A prévia remota de sincronização e sua confirmação continuam separadas e protegidas contra alterações.

A sincronização exige prévia e confirmação. Mudanças no catálogo, regras ou estado remoto invalidam a prévia. As gravações são verificadas após a execução. Uma resposta incerta produz operação interrompida, que pode ser retomada por nova prévia. O identificador da aplicação na descrição permite reencontrar uma playlist criada numa resposta incerta.

As playlists são criadas fora do perfil público. O acesso privado é ajustado no cliente Spotify. Edições diretas de conteúdo e ordem nas playlists gerenciadas são recompostas conforme as regras na sincronização seguinte.

## Curtidas e manutenção

A limpeza é solicitada pelo painel, com prévia. As 50 curtidas mais recentes por `added_at` ficam protegidas. Para retirar uma curtida antiga, a faixa deve ter classificação válida e presença verificada numa playlist gerenciada. O estado é consultado novamente antes da execução e a proteção é refeita antes de cada lote. Os dados do catálogo ficam preservados.

O progresso é salvo por faixa e etapa. Falhas de fonte permitem continuar o restante. Limites de serviço pausam as consultas afetadas. A retomada reutiliza as evidências válidas e refaz consultas com falha. Backups são criados antes de operações em lote, com restauração pelo painel e retenção de dez cópias. Categorias com vínculos são arquivadas.

O painel apresenta contagens únicas do catálogo, distribuição por categoria e pai dominante, novas classificações na sessão, pendências, falhas e resultado das decisões automáticas conferidas pelo usuário.

As configurações apresentam uma conferência local dos requisitos de importação, distinguindo fontes opcionais. O retorno OAuth utiliza a rota local definida em `SPOTIFY_REDIRECT_URI`, com formato válido e sem conflito com as demais páginas da aplicação. A porta publicada deve corresponder à URI já cadastrada no Spotify. A conferência de preenchimento não certifica a disponibilidade de serviços nem a validade remota das credenciais.

O catálogo permite exportar para CSV toda a seleção filtrada, além da página visível. O relatório conserva a identidade por URI, distingue gênero principal e subgênero segundo o pai dominante, indica sugestões, justificativas, datas e necessidade de revisão. A exportação é uma leitura local, sem consultas ou gravações no Spotify, e protege textos contra interpretação como fórmulas em planilhas.

## Painéis visuais

O dashboard possui três abas: Visão geral, Biblioteca e Análise. A primeira destaca foto, nome e link do perfil Spotify, três totais em anéis, quatro listas com capas reais, sem botões para revisar ou executar tarefas. Antes das capas, uma grade de anéis expansível para baixo exibe os gêneros e subgêneros cadastrados. O controle de expansão fica no cabeçalho. Biblioteca apresenta compartilhamento entre origens, possíveis duplicatas e arquivos locais. Análise apresenta idiomas, classificação, regras pessoais, instrumentais, tags diretas do Last.fm e datas disponíveis, em anéis proporcionais e com denominadores explícitos. Os anéis abrem listas locais somente de leitura; arquivos locais mostram os nomes registrados no Spotify, pois nomes físicos e caminhos não são disponibilizados. Rankings, histórico e detalhes de consulta ficam fora do resumo principal.

Gêneros podem ser buscados por nome ou subgênero e filtrados pela presença de músicas. As playlists têm busca por nome e filtros de ativas, pendentes e pausadas. As buscas ignoram diferenças de acentos e maiúsculas. Pendentes incluem regras ativas que ainda não estão sincronizadas.

O movimento decorativo é independente do progresso real. O equalizador de sessão só se anima enquanto há um trabalho em andamento. A interface permite pausar as animações, respeita movimento reduzido e pausa decoração quando a aba está oculta. As preferências de apresentação ficam no navegador.

## Fluxo por origem e acompanhamento

A visão geral apresenta o perfil da conta, totais reais em anéis, capas de playlists e um aviso compacto apenas durante uma execução. Metadados ainda não consultados aparecem sem valor, até a atualização da conta. Biblioteca mostra curtidas e playlists com capas reais, cartão de coração para curtidas e quantidades remotas e locais. As listas de músicas e fichas de faixa abrem em pop-ups; as fichas têm abas e link para ouvir no Spotify. Inspecionar uma lista não importa suas músicas. As listas usam páginas de até 50 entradas.

A importação e análise podem abranger uma, várias ou todas as origens. Selecionar playlists não inclui obrigatoriamente as curtidas. A importação substitui somente os vínculos das origens consultadas e conserva os demais. No catálogo é possível selecionar a página ou todas as músicas do filtro atual para análise ou confirmação de idioma, preservando as decisões confirmadas.

Consultas independentes usam filas por fonte, janela limitada de faixas e controle de frequência por requisição, inclusive nas tentativas. MusicBrainz mantém uma requisição a cada 1,1 segundo e um worker; Last.fm e LRCLIB têm workers configuráveis e intervalos locais. Limites pausam a fonte afetada. O usuário pode parar a sessão ou uma fonte individual; respostas já em andamento são aguardadas e resultados concluídos ficam salvos. Uma importação parada antes da transação não substitui os vínculos antigos.

A página Análise mostra faixa, artista, fonte, estado e duração das consultas em andamento. O painel expansível conserva os últimos 200 eventos com destino sem parâmetros, resposta HTTP, espera, tentativa e erro. Não conserva letras, chaves nem tokens. O processo da aplicação pode rodar em segundo plano, com log local próprio, separado desse acompanhamento de consulta.


## Calibração e diagnóstico

O diagnóstico é uma operação explícita sobre uma gravação do catálogo por provedor, sem mudar classificação ou evidências. Tentativas ficam registradas com estado, HTTP e código conhecido, tempo e número de requisições, sem letras ou credenciais. Erros não apagam evidências positivas; evidências positivas dos provedores externos são reutilizadas enquanto a identidade da gravação permanecer válida.

Português genérico exige confirmação da variante brasileira em uma fila própria, com seleção em lote, prévia de efeito e validação da taxonomia e das evidências das faixas selecionadas. Faixas confirmadas e idiomas desconhecidos não entram nessa fila.

Uma amostra tem 50 gravações revisadas pelo usuário, com composição substituível antes do início: 30 referências propõem critérios e 20 validam resultados. Referências fixas do projeto ficam fora. Propostas exigem ao menos duas gravações com créditos principais distintos, sem conflito nas referências. A avaliação não usa os rótulos para predizer nem muda decisões do catálogo. A aprovação manual exige uma avaliação atual, ao menos um resultado automático e nenhum erro conhecido nas 20 gravações; cobertura, abstenções e acertos têm denominadores explícitos. Sem esses requisitos, os critérios atuais permanecem.

A atualização do esquema inclui backup antes da migração e mantém restauração de backups anteriores. As implicações da política publicada em dezembro de 2026 estão documentadas em [Spotify em 2026](spotify-2026.md); a implementação não afirma autorização para enriquecimento, análise ou uso do nome atual sob a política atualizada.


## Desconexão e estado vazio

Desconectar remove a autorização e todos os dados locais da conta: perfil, origens, faixas, evidências, decisões, calibrações, histórico, prévias, propostas, regras locais de playlists e backups. Ao iniciar sem autorização, dados antigos da conta são limpos. A Biblioteca não apresenta origens enquanto estiver desconectada e os indicadores da conta ficam zerados. Os perfis de gêneros e as configurações do aplicativo não representam dados de biblioteca nem exemplos fictícios.

A revisão individual e a confirmação de idioma permanecem disponíveis durante a coleta. Transações locais curtas são serializadas; respostas tardias preservam confirmações manuais. As prévias de idioma não são invalidadas por alterações em outras faixas. Mudanças de regras, importação, restauração e operações no Spotify permanecem exclusivas. O catálogo permite filtrar os motivos da revisão e classificar o filtro somente com evidências já salvas.

A fila `/languages` permite reprocessar análises antigas incertas da letra e executar buscas alternativas para ausências antigas. Versões do detector e da busca ficam no payload LRCLIB. Os resultados não vencem por tempo; atualização de análise é uma ação explícita. As tarefas usam somente LRCLIB, preservam decisões aceitas e idiomas manuais, podem ser paradas e retomadas sem refazer itens da versão atual. Ausência de texto não autoriza inventar idioma nem instrumental.

Na busca LRCLIB, a ausência de créditos secundários pode ser aceita apenas quando o crédito principal é exato, o título e a versão coincidem, o álbum é o mesmo e a duração difere no máximo dois segundos. Créditos explicitamente divergentes e letras conflitantes continuam rejeitados. O payload registra o método de identidade para auditoria; as regras de identidade MusicBrainz e Last.fm permanecem independentes.


## Organização do fluxo

A navegação lateral contém Visão geral, Análise, Playlists e Configurações. Análise reúne sincronização seletiva ou completa da biblioteca, coleta automática de tags/idiomas/datas, revisão de idiomas, calibração, classificação automática e revisão manual, nessa ordem. Dados das músicas, Tags do Last.fm e Confirmações são subabas de apoio. Playlists reúne montagem e geração de playlists, configuração de gêneros e limpeza de curtidas.

A coleta iniciada pela interface salva as evidências e atualiza idiomas e datas, preservando gêneros e confirmações. A classificação musical é uma ação posterior, usando os dados salvos. A confirmação da variante brasileira não executa classificação musical. As rotas anteriores e as proteções de parada, cache, prévias e decisões manuais continuam válidas.


A entrada da área Análise prioriza três números do catálogo Spotify (músicas sincronizadas, idiomas definidos e idiomas pendentes), a próxima ação sugerida e a sessão atual ou anterior. A recomendação distingue sessão ativa, falta de idiomas, calibração, classificação, revisão e catálogo pronto, sem bloquear a navegação entre etapas. Pausas por cota são explicitadas como resultado da última pesquisa, sem afirmar a disponibilidade atual da conta.

As seis etapas têm rótulos curtos e ficam visíveis em duas linhas no celular. Dados das músicas, Tags do Last.fm e Confirmações ficam no menu Ferramentas de apoio. As opções de fontes, atualização explícita de cache, detalhes das consultas e diagnóstico são expansíveis. O enriquecimento usa automaticamente todas as seis integrações: MusicBrainz, ListenBrainz, Discogs, Last.fm, LRCLIB e Genius. Preferências antigas de seleção de fontes não limitam novas coletas. A revisão de idiomas mostra primeiro as pendências, com pesquisa automática disponível em uma seção expansível.

O dashboard não apresenta ações de revisão ou sincronização. A prévia da biblioteca ordena os cartões por quantidade de músicas. Os pop-ups possuem quadro estável durante carregamento e exibição; o loading comum é uma soundwave visual com dimensões fixas, respeitando movimento reduzido.


As tags preservam seu texto original e têm um uso separado na tela de Tags do Last.fm: gênero com correspondência ativa, candidato pesquisado ou rascunho, idioma/origem, época, descrição/contexto, desconhecida ou ignorada por regra pessoal. O filtro de uso é independente da origem (faixa, álbum ou artista). Somente correspondências aprovadas e famílias ativas sustentam decisões de gênero; tags auxiliares não definem gênero e não podem receber uma correspondência de gênero. Tags desconhecidas ficam para revisão, sem descarte. A exclusão da decisão de gênero não remove a evidência nem altera os mecanismos próprios de idioma e datas.

O dashboard tem as abas Visão geral, Biblioteca, Gêneros e Análise, nessa ordem. A distribuição por gênero foi movida da Visão geral para Gêneros, mantendo a expansão vertical e os pop-ups de músicas.

Falhas de conexão, autorização, conteúdo indisponível, limite de consultas e erros internos têm mensagens em português. Consultas em pop-up permitem tentar novamente. Falhas durante alterações avisam quando o resultado não pôde ser confirmado e não repetem o envio automaticamente. Quando o painel perde a conexão, conserva os dados e informa que os números são da última atualização. Detalhes técnicos de erros internos ficam no log.


A prévia “Na sua biblioteca” apresenta até seis cards reais: curtidas fixadas no início e até cinco playlists em ordem decrescente de quantidade. Com até seis origens disponíveis, todas são exibidas, sem preencher espaços com dados fictícios.

O dashboard da Biblioteca distingue playlists importadas (do Spotify para o catálogo) e playlists de gêneros geradas (do app para o Spotify, com publicação concluída e regra de inclusão de gênero/subgênero). Uma mesma playlist pode pertencer aos dois indicadores; eles não são somados.

A entrada temporária Componentes da barra lateral apresenta os componentes reais de interface, prévias visuais de carregamento, erro e ausência de resultados, labels, botões e ícones. Os anéis usam dados reais do catálogo; as prévias de estados são explicitamente identificadas e não iniciam coletas. O erro usa a cor vermelha dos anéis de pendências e uma nota musical riscada. Consultas sem resposta têm tempo limite, respostas JSON inválidas têm mensagem própria e formulários em pop-up bloqueiam envios repetidos enquanto aguardam resposta. A página temporária pode ser removida sem alterar os componentes reutilizáveis.

O erro de atualização dos indicadores ocupa o próprio bloco de dados do dashboard, abaixo do título da aba, em um template de dimensões consistentes com símbolo, mensagem curta e ações. Não é inserido um banner acima do perfil. Os detalhes podem abrir em popup sem uma nova chamada ao servidor; os dados salvos reaparecem quando a atualização volta a funcionar.

O conteúdo da antiga aba Análise do dashboard fica dividido em Progresso (idiomas, datas e pendências) e Fontes e tags (tags disponíveis e dados por serviço). A ordem das abas é Visão geral, Biblioteca, Gêneros, Progresso e Fontes e tags; ambas preservam os detalhes em popup, a grade de três cards e o template local de erro.


O fluxo guiado da Análise segue Músicas → Enriquecer → Idiomas → Gêneros → Calibrar → Classificar → Revisar → Gerar playlists. Cada etapa tem Voltar e Próximo, sem iniciar operações apenas pela navegação. O mapa completo fica recolhido. A Biblioteca tem seleção e conferência antes da importação. A importação isolada não inicia enriquecimento; a próxima etapa possui uma ação explícita para buscar dados. Coletas e o fluxo principal de idiomas usam a seleção persistida; classificação e revisão filtram essa seleção e a amostra de calibração é criada a partir dela. Com menos de 50 gravações elegíveis, a interface orienta ampliar a seleção ou continuar com os critérios existentes. O cadastro dos gêneros fica depois do enriquecimento, e a criação/publicação de playlists conserva as prévias existentes.

As opções do enriquecimento listam as fontes, seus papéis e a mediana de até 200 tarefas com correspondência e requisição registrada por fonte, calculada apenas sobre o histórico local. Ausência de registros suficientes fica explícita. Lotes, dependências, esperas e tentativas impedem usar esses números como promessa de duração. Nenhuma coleta é iniciada para atualizar essa tabela.


A etapa final da análise é Preparar playlists. O usuário escolhe os gêneros com faixas publicáveis e cria rascunhos locais, um por gênero. Repetir essa ação reutiliza os rascunhos da mesma seleção, preservando edições manuais. Os rascunhos guardam o recorte do repertório em `catalog_scope`, compartilhado pela montagem local e pela sincronização: origens mantêm vínculo dinâmico com playlists/curtidas, enquanto uma seleção explícita de URIs fica fixa. O editor identifica esse recorte e permite removê-lo explicitamente com Usar todo o catálogo. Arquivos locais continuam fora da montagem automática. Nada é enviado ao Spotify ao preparar rascunhos; publicação usa a prévia e confirmação existentes.

O fluxo mostra o total de músicas e as playlists/curtidas selecionadas em cada etapa. O menu Análise retoma a etapa visitada para a seleção atual; durante uma execução, abre o acompanhamento. A posição é uma preferência de navegação, sem iniciar coletas, e é descartada junto com os dados da conta ao desconectar.


A primeira etapa fica dentro de Análise em `/analysis/select` (a rota `/library` permanece compatível). Oferece Biblioteca toda (playlists disponíveis e curtidas) ou Playlists e curtidas. A análise é selecionada por origens, sem seleção de faixas individuais. Próximo abre a conferência em um popup de tamanho estável, com ações fixas e conteúdo rolável. Fechar, Escape ou Voltar à seleção preservam as escolhas e devolvem o foco ao botão Próximo; somente a confirmação importa as origens selecionadas. Consultar músicas de uma playlist nessa etapa não oferece botões de iniciar coleta. O botão Análise abre a seleção; Retomar análise anterior é explícito. A navegação inferior mostra a posição e o número de etapas restantes, com espaço reservado para não cobrir o conteúdo. Esta refatoração altera a seleção e a apresentação do progresso, preservando as etapas seguintes.


As subabas de propriedade foram removidas do seletor de playlists. Todas as origens, incluindo seguidas, aparecem por padrão com identificação por linha. A barra mostra primeiro Selecionar todas, depois o seletor de alcance Só minhas e curtidas / Minhas + seguidas e nenhuma ação de limpeza separada. O primeiro botão alterna para Limpar seleção quando há itens marcados, mantendo a largura. O seletor afeta as marcações em lote e mantém a sincronização já implementada; não filtra a exibição. A busca por nome permanece disponível.

A propriedade é determinada pelos dados do Spotify, independentemente da visibilidade pública ou privada, e preservada nas atualizações e importações. Externas acessíveis são permitidas. Registros sem proprietário confirmado podem ser marcados individualmente.

Antes da primeira seleção, o seletor configura Selecionar todas; depois, inclui ou remove seguidas imediatamente sem alterar próprias ou curtidas. Alterações individuais nas seguidas atualizam o seletor. Limpar seleção restaura o alcance inicial, sem seguidas, e devolve o rótulo Selecionar todas. As ações e os controles da etapa usam altura mínima de 42 px e tipografia consistente. O formulário envia source_mode selected para preservar as marcações reais. A busca não limita o alcance da seleção em lote.

As linhas compactas mostram capa, nome, origem, total de faixas e seleção por fundo, borda e check, com controle nativo acessível por teclado. Depois de escolher o tipo de seleção, os dois cards iniciais ficam compactos, sem descrições repetidas.

O aviso de duração aparece somente quando a seleção ativa inclui seguidas, inclusive na conferência. Lista as playlists incluídas com links de consulta, até cinco nomes e expansão para baixo. Em Playlists e curtidas, os nomes ficam recolhidos. Em Biblioteca toda, quantidade de seguidas, impacto no tempo, nomes/capas e explicação da importação ficam reunidos em um único aviso, nessa ordem. As capas vêm do Spotify. Desmarcar todas as externas remove o alerta.

O botão Próximo mantém o verde, texto escuro, seta vetorial e altura mínima de 42 px. Orientações de bloqueio ficam acessíveis a leitores de tela, sem texto visível acima do botão.

A confirmação mostra um resumo da origem escolhida, conta playlists separadamente das curtidas e lista todas as origens incluídas com as capas e os metadados já disponíveis. Não estima músicas únicas antes da importação. Um único aviso resume as seguidas incluídas. A explicação da próxima etapa e os botões ficam fixos; só o repertório rola. Ajustar seleção ou fechar preserva as escolhas.

O popup também soma as quantidades informadas pelo Spotify para as origens selecionadas, incluindo curtidas, e mostra o número ao lado de um ícone de música no resumo, sem quadro ou texto adicional visível. O tooltip e a descrição acessível explicam que repetições entre origens entram novamente na soma. Não apresenta esse valor como músicas únicas. Se alguma contagem estiver ausente, mostra ≥ antes do total parcial e informa as origens sem contagem no tooltip; se todas estiverem ausentes, mostra um travessão com descrição de indisponibilidade. Abrir o resumo não consulta serviços.

A etapa Enriquecer tem uma ação principal, Iniciar enriquecimento, e um único resumo da seleção com Alterar seleção. Cabeçalhos, mapa e instruções repetidos foram retirados dessa página. A escolha de fontes não é exposta ao usuário; o sistema usa todas e reaproveita resultados concluídos. Informações das fontes e do scraping aparecem somente nos logs. O acompanhamento da sessão fica no topo, com uma única barra de progresso da execução. Ver logs abre os registros coloridos por serviço, mantendo horário, nome do serviço, faixa e estado como texto. Parar sessão permanece visível fora dos logs; faixa atual, resumo por serviço e parar fonte ficam nessa área expansível. A barra inferior continua representando as etapas do fluxo, sem duplicar o progresso da execução. Dados das músicas, tags, confirmações e diagnóstico ficam em Ferramentas avançadas. Nenhuma consulta é iniciada pela navegação.

Os logs usam eventos reais, com renderização de texto segura, atualização somente quando os eventos mudam e preservação da posição de leitura quando o usuário sai do final. Cores distintas identificam as fontes; falhas também têm texto destacado. A etapa Enriquecer não inclui uma segunda barra de busca de idiomas.

O enriquecimento usa um único card para seleção, progresso, ação, opções e logs. Há um único botão principal: Iniciar enriquecimento quando ocioso; Parar enriquecimento durante uma sessão de análise; Parando… após o pedido de parada, bloqueado até o encerramento. O botão usa o endpoint de iniciar ou parar conforme o estado real recebido. Não há seletor de fontes; ao parar, evidências concluídas permanecem salvas. Ferramentas avançadas ficam recolhidas dentro do mesmo card. Uma execução de outra área bloqueia o início e não vira alvo de parada desse botão.

A leitura de páginas do Last.fm suporta execução sem janela por LASTFM_BROWSER_HEADLESS=true. O Genius usa HTTP, sem navegador visível. Logs identificam a coleta por scraping, separam música, serviço, situação e descrição, usam horário de São Paulo e recolhem detalhes técnicos quando há uma explicação mais clara. A coleta não abre uma janela como fallback automático.

O card estima o tempo das consultas pendentes usando até 200 grupos de tentativas recentes por fonte, inclusive falhas com requisição. Grupos de lote ListenBrainz não multiplicam uma duração compartilhada por cada faixa. A faixa aproximada usa quartis históricos, concorrência real e intervalos por requisição. Filas paralelas usam o maior tempo, com a dependência MusicBrainz → ListenBrainz considerada no limite superior. Evidências válidas são descontadas sem expirar dados ou consultar serviços. O cálculo antes da fila usa a seleção atual; a execução guarda a base e atualiza a previsão com tarefas encerradas e esperas registradas. Ausência de histórico e fontes pausadas impedem uma previsão completa; o resultado não é garantia nem medição de cobertura.

Ver logs permite filtrar por serviço, mantendo Todos os serviços por padrão. O filtro lista todas as integrações cadastradas, agrupando as que têm fila nesta sessão e as de outras etapas e ferramentas; preserva a escolha e os detalhes expandidos quando chegam registros, mostra a contagem visível e informa quando não há registros daquela fonte. Filtrar não interrompe a coleta nem altera o histórico salvo.

Diagnóstico de 31/12/2026: os registros locais do MusicBrainz alternaram 503 e respostas 200. A MetaBrainz descreve a sobrecarga e limitação global em https://blog.metabrainz.org/2026/12/29/overloaded-apis-503-responses-and-the-global-rate-limit/ . Respostas 503 isoladas não comprovam queda total nem bloqueio pessoal; os logs descrevem a consulta como temporariamente ocupada ou limitada. O cliente mantém o intervalo mínimo de um segundo e as tentativas limitadas existentes.

Cada registro dos logs exibe uma tag após o nome da fonte: S para consulta concluída ou cache reutilizado, E para falha e V para andamento/detalhes. S indica sucesso da operação, sem afirmar que houve correspondência de música. Os filtros de serviço e nível se combinam e permanecem selecionados durante atualizações. O painel informa que mostra apenas os últimos 200 eventos e usa os contadores reais para explicar fontes já concluídas ou com cache, sem reconstruir nem inventar eventos antigos.

O filtro de serviços já vem completo no HTML e só reconstrói suas opções quando muda o catálogo ou a composição da sessão, preservando o foco do seletor durante atualizações.

Ao final da etapa, um card independente lista as integrações e atualiza seu estado pelas consultas observadas. I amarelo representa mistura de respostas e falhas; verde representa respostas bem-sucedidas; vermelho representa falhas sem respostas bem-sucedidas na janela observada; cinza informa ausência de consulta recente. A janela é de uma hora, com até 20 tentativas reais por fonte, incluindo respostas sem correspondência e excluindo cache e consultas paradas. Erros de configuração/autorização também são mostrados. O status descreve a integração observada, sem prometer disponibilidade global nem disparar sondagens externas. Sessões antigas usam os eventos de resposta/falha recentes até o backend atualizado estar disponível.

Erros dos logs mostram HTTP seguido do código quando o evento registra um código HTTP explícito. Novas falhas preservam o código da exceção e o campo estruturado http_status; registros antigos usam apenas códigos explicitamente presentes na mensagem. Sem essa informação, exibem Sem código HTTP, sem presumir códigos de timeouts ou erros locais.

A tabela extensa de serviços/tempos e Ferramentas avançadas foram retiradas da tela de enriquecimento. Cada serviço do card de status tem Detalhes, abrindo um popup local de tamanho estável. Ele reúne função, etapa, tempo histórico, estado observado, contadores da sessão, funcionamento da integração e o motivo de não haver consulta recente. Dados em cache, fontes de outras etapas, integrações auxiliares e ferramentas opcionais têm explicações distintas. Abrir detalhes não inicia consultas externas.

O popup de serviço organiza estado e última observação no topo, três indicadores reais da sessão (processadas, dados reutilizados e falhas), finalidade, etapa, tempo histórico e tamanho da amostra. Detalhes de funcionamento ficam recolhidos; o rodapé permite abrir os logs já filtrados para esse serviço. Ausência de contador é mostrada por travessões, sem simular zeros.

Um card compacto acima do status resume o fluxo em três partes: importação Spotify; enriquecimento com as seis fontes em paralelo; serviços de resgate de idioma para pendências. Identifica o que cada fonte busca, a dependência do ListenBrainz e o caráter opcional do índice por Spotify ID.

O card Fluxo das consultas usa o mesmo catálogo de fontes do card de status, com contagem real e cada integração em uma entrada própria, sem agrupar nomes ou omitir alternativas em notas. Mostra a etapa de cada fonte e o que ela busca, em três colunas no desktop e uma no celular. Genius API e scraping aparecem separados; o índice público fica explicitamente marcado como opcional.

O card Como buscamos os dados é exclusivamente explicativo: usa uma faixa visual de três etapas e blocos estáticos para as 12 fontes, com ícone e função em uma linha curta. Todas permanecem visíveis, sem botões, setas de ação, hover de seleção ou eventos de clique. Os popups continuam acessíveis apenas em Detalhes no card de status.

O card explicativo distingue a importação já realizada do processamento por música: conferir cache por fonte, consultar somente pendências em filas paralelas e reunir/salvar os resultados. Um exemplo de cache por fonte deixa claro por que uma música pode dispensar Last.fm e ainda precisar de MusicBrainz. A sequência de busca de idiomas, seus critérios de parada e regras pessoais são explicados somente na própria etapa Idiomas.

As etapas posteriores ao enriquecimento compartilham cabeçalho, resumo compacto da seleção, tamanhos de botões, grades de três colunas e navegação inferior. Idiomas tem uma busca principal que alterna para parada; conta ChatGPT, origem dos dados e relatórios ficam recolhidos. Parar essa busca retorna a Idiomas. Gêneros oferece busca local e edição por faixa/idioma/hierarquia; arquivados são filtráveis. Calibração mantém a divisão real 30/20 e apresenta uma música por vez em seções expansíveis. Classificação usa somente evidências salvas; reaplicação explícita fica recolhida. Revisão concentra a confirmação nos popups e atualiza o filtro atual após uma alteração confirmada. Preparar playlists mostra contagens reais de gêneros e rascunhos, seleção por borda e um botão de lote alternável. Rascunhos continuam locais; a publicação conserva sua etapa própria. Nenhum gênero, idioma, critério ou playlist é alterado apenas pela navegação.

Cada etapa explica apenas sua responsabilidade. O card de enriquecimento descreve cache, filas paralelas e salvamento, sem antecipar o fluxo de Idiomas. O catálogo de fontes continua disponível, sem repetir a sequência da etapa seguinte.

O scraping do Genius reutiliza um cliente HTTP com pool de conexões durante a execução. O cliente é fechado ao encerrar/parar a sessão e reiniciado com segurança na próxima, evitando uma nova conexão por música sem aumentar workers, limites ou tentativas. Essa otimização reduz sobrecarga de conexão; o ganho total depende da latência e dos intervalos impostos pela fonte.

A legenda do status usa os mesmos símbolos e cores da lista, com uma definição curta para cada estado: resposta bem-sucedida, alternância entre respostas e falhas, falhas recentes ou ausência de observação. A nota identifica a janela de uma hora e esclarece que dados reutilizados não verificam disponibilidade atual.
