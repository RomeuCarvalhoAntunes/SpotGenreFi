# Especificação de comportamento (SDD)

## Objetivo e limites

Organizar a biblioteca pessoal do Spotify em playlists inteligentes de gêneros subjetivos, mantendo a decisão final do usuário. Entrada: curtidas e playlists próprias ou colaborativas da conta conectada. Saída: playlists geradas, primeiro privadas e depois públicas por ação explícita. Músicas de playlists apenas seguidas ficam fora da primeira versão.

## Regras do domínio

- Uma URI de faixa representa uma entrada distinta no catálogo. Remixes, gravações ao vivo e outras versões não são fundidos automaticamente. A mesma URI pode ter várias ocorrências de origem.
- Cada faixa publicável deve ter exatamente um gênero principal, zero ou mais secundários explícitos, zero ou mais subgêneros, versão, idioma e região. `mul` marca idioma misto; `zxx` marca ausência de letra.
- Um subgênero herda somente seu gênero principal dominante. O outro gênero de origem só recebe a faixa se for escolhido explicitamente como secundário.
- Regiões são rótulos editoriais configurados pelo usuário; idioma da letra é um dado separado. A primeira sugestão automática usa a relação pt → brasileira, es → latina, en → internacional, mas pode ser corrigida.
- A data da playlist usa correção manual, depois lançamento externo da gravação, depois lançamento do álbum. Data desconhecida vai ao fim. A faixa mais recente aparece no início.
- Regras de playlist são árvores de grupos E/OU de até seis níveis, com condições para gênero, subgênero, região, idioma, lançamento, versão, curtida ou artista.

## Critérios de aceite

1. Importação interrompida antes da gravação não altera o snapshot anterior nem apaga classificações confirmadas.
2. Reimportar a mesma biblioteca não duplica a faixa; suas ocorrências em playlists continuam identificáveis.
3. A página de uma faixa mostra evidência externa, classificação sugerida e decisão confirmada separadamente.
4. Classificador treina apenas com decisões confirmadas; métricas de validação aparecem antes de qualquer aceitação automática por classe.
5. A geração privada é bloqueada enquanto houver faixa publicável pendente ou sem cobertura para algum gênero atribuído (principal, secundário ou subgênero). Atualizar regra ou catálogo invalida a sincronização anterior.
6. Tornar playlists públicas exige que todas tenham sido geradas e sincronizadas como privadas após a última mudança.
7. A remoção de curtidas refaz a leitura ao vivo, retém as 50 mais recentes por `added_at`, verifica a presença de todas as curtidas nas playlists privadas e grava backup antes do primeiro `DELETE`.
8. Após a remoção, a importação inclui as playlists geradas como origem. Faixas antes apenas curtidas continuam no catálogo. A publicação pública requer nova sincronização privada para refletir regras que dependam de “curtida”.

## Próximas tarefas de produto

- Substituir a taxonomia fictícia por sua lista real e validar casos de fronteira.
- Medir acerto por gênero com exemplos reais; ajustar fontes e limiares somente a partir desses erros.
- Testar o fluxo completo em sua conta Premium com um pequeno conjunto antes de catalogar a biblioteca inteira.
- Adicionar uma fonte licenciada de letra ou áudio somente se a cobertura gratuita de idioma for insuficiente e houver permissão aplicável.
