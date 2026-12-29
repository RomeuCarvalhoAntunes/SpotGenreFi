"""Textos de orientação da interface, sem regras de classificação."""

STAGE_GUIDES = {
    "prepare-playlists": {
        "description": "Escolha os gêneros e prepare os rascunhos locais das playlists. Confira a montagem e a ordem antes de publicar.",
        "parts": (
            (
                "Preparar",
                "Cria regras por gênero usando o repertório desta análise. Não altera o Spotify.",
            ),
            (
                "Conferir e ordenar",
                "Abra cada rascunho para ajustar filtros e ordenação e ver a montagem.",
            ),
            (
                "Publicar",
                "Na página de playlists, prepare a prévia do Spotify e confirme as mudanças.",
            ),
        ),
        "next": ("/playlists", "Conferir e publicar playlists"),
    },
    "library": {
        "description": "Escolha quais músicas entram no catálogo: algumas playlists, suas curtidas ou toda a biblioteca.",
        "parts": (
            ("Atualizar playlists", "Busca a lista atual de origens da sua conta."),
            (
                "Selecionar",
                "Os cards marcados definem quais origens serão sincronizadas.",
            ),
            (
                "Importar músicas",
                "Importa as músicas. A busca de dados só começa na próxima etapa, quando você solicitar.",
            ),
        ),
        "next": ("/analysis", "Depois, acompanhe a coleta"),
    },
    "automatic": {
        "description": "A coleta busca tags, idiomas e datas. Acompanhe as consultas e veja o que falta antes de classificar os gêneros.",
        "parts": (
            (
                "Próxima ação sugerida",
                "Indica o próximo passo com base nos dados atuais; nenhuma consulta é iniciada só por abrir a página.",
            ),
            (
                "Sessão",
                "Mostra o andamento da seleção atual ou da última execução. Parar preserva o que já terminou.",
            ),
            (
                "Buscar dados pendentes",
                "Consulta as fontes escolhidas apenas para o que falta no catálogo sincronizado.",
            ),
            (
                "Fontes e opções",
                "Permite escolher os serviços e, quando você quiser, refazer consultas já concluídas.",
            ),
            (
                "Detalhes e diagnóstico",
                "Os detalhes mostram o registro das consultas. O diagnóstico verifica uma faixa real por serviço, sem reanalisar toda a biblioteca.",
            ),
        ),
        "next": ("/languages", "Depois, revise os idiomas"),
    },
    "languages": {
        "description": "Confira os idiomas encontrados e resolva as pendências. A origem informa se o resultado veio de uma fonte, de uma regra pessoal ou da sua confirmação.",
        "parts": (
            (
                "Buscar automaticamente",
                "Percorre LRCLIB, Genius e as alternativas apenas para pendências. A API Genius sugere; o texto confere. Etapas encerradas e idiomas definidos têm contagens separadas.",
            ),
            (
                "Conferir fontes",
                "Abre os dados e os motivos que sustentam ou impedem a identificação.",
            ),
            (
                "Confirmar idioma",
                "Aplica sua escolha às músicas selecionadas. Esta ação altera somente o idioma.",
            ),
            (
                "Inferência pelo título",
                "Quando habilitada, só entra após todas as etapas da busca de idiomas, inclusive após falhas. Registra a regra pessoal, não confirmação pela letra.",
            ),
        ),
        "next": ("/analysis/genres", "Depois, cadastre seus gêneros"),
    },
    "calibration": {
        "description": "Revise uma amostra de 50 músicas para mostrar como você percebe os gêneros e avaliar os critérios propostos.",
        "parts": (
            (
                "Amostra",
                "30 músicas servem de referência e 20 ficam separadas para verificar os resultados.",
            ),
            (
                "Sua percepção",
                "Marque o gênero e o idioma da faixa. O artista não determina o gênero.",
            ),
            (
                "Propor e comparar",
                "O sistema prepara critérios e compara os resultados antes de você aprovar ajustes.",
            ),
        ),
        "next": ("/analysis/classification", "Depois, classifique as músicas"),
    },
    "classification": {
        "description": "Aplique seus critérios aos dados já salvos para atribuir os gêneros automaticamente, sem iniciar novas consultas.",
        "parts": (
            (
                "Classificar esta seleção",
                "Usa todas as músicas que correspondem aos filtros atuais.",
            ),
            (
                "Classificar selecionadas",
                "Usa os checkboxes; selecionar todas as músicas do filtro inclui também as outras páginas.",
            ),
            (
                "Recatalogar",
                "Substitui decisões automáticas fixadas pelos critérios atuais quando você solicitar. As confirmações manuais são preservadas.",
            ),
        ),
        "next": ("/analysis/review", "Depois, revise os casos pendentes"),
    },
    "review": {
        "description": "Resolva os casos em que o sistema não decidiu com segurança. Sua confirmação tem prioridade nas próximas execuções.",
        "parts": (
            ("Filtros", "A seleção inicial mostra as músicas que precisam de revisão."),
            (
                "Revisar",
                "Abre a faixa em um popup com as evidências, gênero, idioma e data.",
            ),
            (
                "Confirmar classificação",
                "Salva sua decisão para aquela faixa e a preserva nas próximas análises.",
            ),
        ),
        "next": ("/playlists", "Depois, prepare suas playlists"),
    },
    "data": {
        "description": "Compare todos os campos das músicas e veja o que cada serviço encontrou.",
        "parts": (
            (
                "Campos visíveis",
                "Escolha as colunas; a preferência fica salva neste navegador.",
            ),
            (
                "Resultado da fonte",
                "Consulta concluída e correspondência com a gravação são informações diferentes.",
            ),
            (
                "Abrir uma música",
                "Mostra os detalhes e a origem de cada informação, usando os dados salvos.",
            ),
        ),
        "next": ("/analysis", "Voltar ao acompanhamento da análise"),
    },
    "tags": {
        "description": "Relacione as tags do Last.fm aos gêneros que você definiu.",
        "parts": (
            (
                "Tags diretas",
                "Pertencem à faixa e podem sustentar a classificação automática.",
            ),
            (
                "Álbum e artista",
                "Servem de contexto para revisão, sem determinar o gênero da faixa.",
            ),
            (
                "Preparar correspondência",
                "Cria um rascunho para conferir o resultado antes de aplicar mudanças.",
            ),
        ),
        "next": ("/analysis/classification", "Continuar para a classificação"),
    },
    "confirmations": {
        "description": "Consulte suas classificações confirmadas e as opções de confirmação de idioma em lote.",
        "parts": (
            (
                "Lista",
                "Começa pelas classificações confirmadas por você; os filtros permitem outras seleções.",
            ),
            (
                "Português brasileiro",
                "Permite conferir e confirmar a variante nas músicas identificadas como português.",
            ),
            (
                "Prévia",
                "Mostra as faixas antes de aplicar a confirmação; a classificação musical é preservada.",
            ),
        ),
        "next": ("/analysis/review", "Voltar à revisão manual"),
    },
    "playlists": {
        "description": "Monte playlists com regras sobre o catálogo classificado e confira a seleção antes de aplicar ao Spotify.",
        "parts": (
            ("Criar playlist", "Defina os filtros, as regras e a ordenação desejada."),
            (
                "Prévia",
                "Confira quais músicas entram e quais ficam de fora antes de sincronizar.",
            ),
            (
                "Sincronizar",
                "Aplica a seleção à playlist gerenciada após sua confirmação.",
            ),
        ),
        "next": ("/genres", "Conferir os gêneros disponíveis"),
    },
    "genres": {
        "description": "Defina seus gêneros, subgêneros, idiomas permitidos e o pai dominante de cada subgênero.",
        "parts": (
            (
                "Gêneros e subgêneros",
                "Representam suas categorias pessoais, atribuídas às faixas.",
            ),
            (
                "Pai dominante",
                "Define qual gênero principal acompanha uma faixa com subgênero de mais de um pai.",
            ),
            (
                "Mudança de critérios",
                "Revise e classifique com os dados salvos quando quiser aplicar novos critérios ao catálogo.",
            ),
        ),
        "next": ("/calibration", "Depois, calibre seus critérios"),
    },
    "cleanup": {
        "description": "Organize as curtidas depois de conferir que as músicas estão preservadas nas playlists gerenciadas.",
        "parts": (
            (
                "Preparar prévia",
                "Verifica as candidatas e preserva as 50 curtidas mais recentes.",
            ),
            (
                "Conferir impedimentos",
                "Músicas sem classificação ou sem presença confirmada em playlist continuam curtidas.",
            ),
            (
                "Confirmar limpeza",
                "Retira apenas as curtidas elegíveis após sua confirmação; os registros continuam no catálogo.",
            ),
        ),
        "next": ("/playlists", "Voltar às playlists"),
    },
}
