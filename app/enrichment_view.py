"""Visões de leitura dos dados finais e das evidências externas salvas."""

from datetime import datetime, timezone
from itertools import combinations
from urllib.parse import urlsplit, urlunsplit
from zoneinfo import ZoneInfo

from app.catalog import CLASSIFICATION_LABELS
from app.domain import LANGUAGES, catalogued
from app.evidence import FAILURES, OUTCOMES, fresh
from app.providers import PROVIDERS, PROVIDER_NAMES, recording_tags
from app.track_data import recording_key
from app.language_resolution import resolve_language
from app.language_decisions import STATE_LABELS

GROUPS = {
    "identity": "Identificação",
    "dates": "Datas",
    "classification": "Classificação",
    "tags": "Tags e evidências",
    "services": "Serviços externos",
}
FIELD_GROUPS = {
    "identity": [
        ("title", "Música"),
        ("artists", "Artistas"),
        ("album", "Álbum"),
        ("duration", "Duração"),
        ("duration_ms", "Duração em milissegundos"),
        ("isrc", "ISRC"),
        ("uri", "URI Spotify"),
        ("album_id", "ID do álbum"),
        ("artist_ids", "IDs dos artistas"),
        ("cover", "Capa do álbum"),
        ("playable", "Disponível no Spotify"),
        ("local", "Arquivo local"),
    ],
    "dates": [
        ("release_date", "Lançamento utilizado"),
        ("date_origin", "Origem do lançamento"),
        ("album_date", "Data do álbum"),
        ("recording_date", "Data da gravação"),
        ("manual_date", "Correção manual da data"),
        ("imported_at", "Importada em"),
        ("liked_at", "Curtida em"),
    ],
    "classification": [
        ("language", "Idioma atual"),
        ("language_code", "Código do idioma"),
        ("language_origin", "Origem do idioma"),
        ("language_state", "Situação do idioma"),
        ("language_rules_version", "Versão das regras de idioma"),
        ("manual_language", "Idioma confirmado"),
        ("genre", "Gênero atribuído"),
        ("genre_id", "ID do gênero"),
        ("primary_genre", "Gênero principal"),
        ("subgenre", "Subgênero"),
        ("status", "Classificação"),
        ("suggestions", "Gêneros sugeridos"),
        ("reason", "Motivo da classificação"),
        ("soundtrack_album", "Marcador de trilha no álbum"),
        ("review_result", "Resultado da revisão"),
        ("reviewed_at", "Revisada em"),
        ("classified_at", "Classificada em"),
        ("classification_revision", "Versão dos critérios"),
        ("fixed", "Decisão fixada"),
        ("fixed_at", "Fixada em"),
        ("engine_version", "Versão do classificador"),
        ("input_hash", "Assinatura da decisão"),
    ],
    "tags": [
        ("lastfm_tags", "Last.fm · tags diretas"),
        ("musicbrainz_tags", "MusicBrainz · tags"),
        ("listenbrainz_tags", "ListenBrainz · tags"),
        ("album_tags", "Tags do álbum · contexto"),
        ("artist_tags", "Tags do artista · contexto"),
        ("source_languages", "Idiomas nas fontes"),
        ("source_dates", "Datas nas fontes"),
        ("conflicts", "Divergências detectadas"),
    ],
    "services": [
        ("matched_sources", "Fontes com correspondência válida"),
        *[(name + "_status", PROVIDER_NAMES[name]) for name in PROVIDERS],
        ("mbid", "ID da gravação MusicBrainz"),
        ("discogs_id", "ID do lançamento Discogs"),
        ("lrclib_id", "ID do registro LRCLIB"),
        ("last_checked", "Última consulta registrada"),
    ],
}
COLUMNS = [
    {"key": key, "label": label, "group": group}
    for group, fields in FIELD_GROUPS.items()
    for key, label in fields
]
PRESETS = {
    "summary": {
        "label": "Resumo",
        "columns": [
            "title",
            "artists",
            "album",
            "language",
            "genre",
            "status",
            "release_date",
            "lastfm_tags",
            "matched_sources",
        ],
    },
    "identity": {
        "label": "Identificação",
        "columns": ["title", "artists", "album", "duration", "isrc", "uri", "mbid"],
    },
    "dates": {
        "label": "Datas",
        "columns": [
            "title",
            "release_date",
            "date_origin",
            "album_date",
            "recording_date",
            "manual_date",
            "liked_at",
            "imported_at",
        ],
    },
    "tags": {
        "label": "Tags e gêneros",
        "columns": [
            "title",
            "language",
            "genre",
            "primary_genre",
            "lastfm_tags",
            "musicbrainz_tags",
            "listenbrainz_tags",
            "album_tags",
            "artist_tags",
            "conflicts",
        ],
    },
    "services": {
        "label": "Serviços",
        "columns": [
            "title",
            "matched_sources",
            *[name + "_status" for name in PROVIDERS],
            "last_checked",
        ],
    },
    "all": {
        "label": "Todos os campos",
        "columns": [column["key"] for column in COLUMNS],
    },
}
SOURCE_STATES = {
    "all": "Qualquer resultado",
    "matched": "Correspondência válida",
    "recording": "Correspondência direta na faixa",
    "context": "Somente contexto de álbum/artista",
    "no_match": "Sem correspondência segura",
    "error": "Última consulta falhou",
    "unqueried": "Ainda não consultada",
    "expired": "Dados incompatíveis com a faixa",
    "dependency": "Identidade dependente ausente",
    "stopped": "Consulta interrompida",
}
MISSING = {
    "all": "Todos os campos",
    "metadata": "Identificação incompleta",
    "isrc": "ISRC ausente",
    "cover": "Capa ausente",
    "recording_date": "Data da gravação ausente",
    "language": "Idioma pendente",
    "genre": "Classificação pendente",
    "lastfm_tags": "Sem tags diretas do Last.fm",
    "mbid": "ID MusicBrainz ausente",
    "conflicts": "Com divergências detectadas",
}
SCOPE_LABELS = {
    "recording": "Direta na faixa",
    "release": "Álbum · contexto",
    "artist": "Artista · contexto",
    "song": "Música · correspondência por título e artista",
}


def timestamp(value):
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
        return (
            (parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc))
            .astimezone(ZoneInfo("America/Sao_Paulo"))
            .strftime("%d/%m/%Y %H:%M")
        )
    except (TypeError, ValueError):
        return str(value)


def display(value):
    if value is None or value == "" or value == []:
        return "—"
    if isinstance(value, bool):
        return "Sim" if value else "Não"
    if isinstance(value, (list, tuple)):
        return " · ".join(str(item) for item in value)
    if isinstance(value, dict):
        return " · ".join(f"{key}: {item}" for key, item in sorted(value.items()))
    return str(value)


def public_link(value):
    try:
        parsed = urlsplit(value or "")
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username
            or parsed.password
        ):
            return ""
        return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "", ""))
    except ValueError:
        return ""


def source_view(track, provider, evidence, attempt, as_of, *, detailed=False):
    from app.genius_validation import text_verified

    payload = evidence.payload if evidence else {}
    matched = bool(payload.get("matched"))
    usable = bool(evidence and fresh(evidence, now=as_of, track=track))
    failed = bool(attempt and attempt.outcome in FAILURES)
    if payload.get("dependency_missing"):
        state = "dependency"
    elif matched and usable:
        state = "matched"
    elif evidence and evidence.error:
        state = "error"
    elif evidence and not usable:
        state = "expired"
    elif evidence:
        state = "no_match"
    elif failed:
        state = "error"
    elif attempt and attempt.outcome == "stopped":
        state = "stopped"
    else:
        state = "unqueried"
    available = payload if matched and usable else {}
    scope = payload.get("scope")
    host = urlsplit(public_link(evidence.url if evidence else "")).hostname or ""
    method = (
        "Regra local · texto do título"
        if provider == "title_language"
        else (
            "Conta ChatGPT · pesquisa web"
            if payload.get("method") == "codex_web"
            else (
                "Scraping · página pública"
                if payload.get("method") == "public_page"
                else (
                    "API"
                    if provider != "lastfm"
                    or payload.get("method") == "track.getInfo"
                    or "audioscrobbler.com" in host
                    else "Não informado"
                )
            )
        )
    )
    if provider == "title_language" and payload.get("method") == "title_text_semantics":
        method = "Conta ChatGPT · interpretação do título"
    elif provider == "lyrics_semantic_review":
        method = "LRCLIB API + ChatGPT · contagem por idioma"
    elif provider == "spotify_id_language":
        method = "Página pública · Spotify ID, título e ISRC exatos"
    elif provider == "primary_artist_language":
        method = "Regra pessoal · idioma habitual de canto documentado"
    elif provider == "genius_language":
        method = "Genius · API oficial de metadados · sem download de letras"
    elif provider == "genius_web":
        method = "Genius · scraping de texto e tags da página da faixa"
    fields = (
        [
            ("Correspondência salva", matched if evidence else None),
            ("ID da música no Genius", payload.get("genius_song_id")),
            (
                "Idioma candidato declarado pelo Genius",
                payload.get("declared_language"),
            ),
            ("Idioma pelo texto Genius", payload.get("text_language")),
            ("Metadado Genius diverge do texto", payload.get("metadata_conflict")),
            (
                "Idioma Genius conferido pelo texto",
                (
                    text_verified(payload)
                    if provider in {"genius_language", "genius_web"}
                    else None
                ),
            ),
            ("Versão da consulta Genius", payload.get("genius_version")),
            ("Versão do scraping Genius", payload.get("genius_web_version")),
            ("Identidade da página conferida", payload.get("page_identity_verified")),
            ("Letra localizada · texto não armazenado", payload.get("lyrics_found")),
            (
                "Idioma inferido pelo cantor principal",
                (
                    payload.get("inferred")
                    if provider == "primary_artist_language"
                    else None
                ),
            ),
            (
                "Cantor principal",
                (
                    payload.get("artist", {}).get("name")
                    if provider == "primary_artist_language"
                    else None
                ),
            ),
            ("Fundamento documentado", payload.get("statement")),
            (
                "Inferido pelo texto do título · regra pessoal",
                payload.get("inferred") if provider == "title_language" else None,
            ),
            ("Versão da regra do título", payload.get("rule_version")),
            ("Versão da revisão da letra", payload.get("language_review_version")),
            ("Modelo da revisão da letra", payload.get("review_model")),
            ("Palavras por idioma", payload.get("languages")),
            ("Participação do idioma dominante", payload.get("dominant_share")),
            ("Participação do segundo idioma", payload.get("runner_up_share")),
            ("Vocalizações sem vocabulário", payload.get("vocalization_words")),
            ("Palavras com idioma incerto", payload.get("uncertain_words")),
            ("Modelo de interpretação do título", payload.get("semantic_model")),
            ("Versão da interpretação", payload.get("semantic_version")),
            ("Fallback após erro", payload.get("after_source_error")),
            ("Fontes com falha", payload.get("fallback_errors")),
            ("Modelo pesquisador", payload.get("llm_model")),
            ("Regra de correspondência", payload.get("matching_rule")),
            (
                "Etapas de pesquisa",
                [x.get("tier") for x in payload.get("search_tiers", [])],
            ),
            ("Raciocínio", payload.get("llm_effort")),
            ("Sugestão do modelo · não é confirmação", payload.get("llm_candidate")),
            ("Evidência conferida independentemente", payload.get("llm_verified")),
            (
                "Fontes conferidas",
                [p.get("url") for p in payload.get("verified_sources", [])],
            ),
            ("Versão da pesquisa", payload.get("llm_version")),
            ("Registro da consulta válido", usable if evidence else None),
            ("Escopo", SCOPE_LABELS.get(scope, "Não informado")),
            ("Método", method if evidence else None),
            ("Consultada em", timestamp(evidence.fetched_at) if evidence else None),
            ("Dados originais obtidos em", timestamp(payload.get("source_fetched_at"))),
            ("Tags diretas", recording_tags(available) if scope == "recording" else []),
            (
                "Tags da obra · Genius · contexto",
                available.get("tags") if provider == "genius_web" else None,
            ),
            ("Tags do álbum · contexto", available.get("album_tags")),
            ("Tags do artista · contexto", available.get("artist_tags")),
            (
                (
                    "Idioma candidato · aguarda conferência"
                    if provider == "genius_language"
                    or (provider == "genius_web" and not text_verified(payload))
                    else "Idioma identificado"
                ),
                LANGUAGES.get(available.get("language"), available.get("language")),
            ),
            (
                (
                    "Palavras nos blocos por idioma"
                    if available.get("analysis_method") == "weighted_text_blocks"
                    else "Contagem de palavras por idioma"
                ),
                available.get("languages"),
            ),
            (
                "Versão da identificação do idioma",
                available.get("language_analysis_version"),
            ),
            ("Método de identificação do idioma", available.get("analysis_method")),
            ("Versão da busca de letra", payload.get("query_version")),
            (
                "Estratégia da busca de letra",
                {
                    "record_lookup": "Registro identificado ou busca exata",
                    "track_and_artist": "Título e artista",
                    "normalized_credit": "Título e crédito normalizados",
                    "title_search": "Busca por título, com validação completa dos candidatos",
                    "no_query": "Busca desta versão já concluída",
                }.get(payload.get("query_strategy")),
            ),
            (
                "Versão dos metadados de idioma",
                payload.get("language_metadata_version"),
            ),
            ("Obras vinculadas · IDs", available.get("language_metadata_work_ids")),
            ("Wikidata · registros vinculados", available.get("wikidata_entities")),
            ("Wikidata · versão da consulta", payload.get("wikidata_language_version")),
            (
                "Wikidata · consulta por Spotify ID e ISRC",
                payload.get("wikidata_direct_version"),
            ),
            (
                "Wikidata · tipos de identificador",
                payload.get("wikidata_identifier_types"),
            ),
            (
                "Idiomas informados nas obras",
                available.get("language_metadata_candidates"),
            ),
            (
                "Resultado dos metadados de idioma",
                payload.get("language_metadata_reason"),
            ),
            (
                "Metadados de idioma consultados em",
                timestamp(payload.get("language_metadata_fetched_at")),
            ),
            (
                "Verificação da letra",
                {
                    "full_credit": "Créditos completos",
                    "exact_album_duration_primary_credit": "Crédito principal, título, versão, álbum e duração coincidentes; créditos secundários não informados",
                    "same_verified_isrc": "Mesma gravação verificada por ISRC, título, versão, créditos e duração · dados locais reutilizados",
                }.get(
                    available.get("identity_method"), available.get("identity_method")
                ),
            ),
            ("Palavras analisadas", available.get("analyzed_words")),
            ("Palavras em blocos sem idioma seguro", available.get("unresolved_words")),
            ("Blocos analisados", available.get("analysis_blocks")),
            (
                "Confiança interna do detector · não representa acurácia",
                available.get("detector_confidence"),
            ),
            (
                "Participação do idioma mais frequente",
                (
                    f"{available['dominant_share'] * 100:.1f}%"
                    if type(available.get("dominant_share")) in (float, int)
                    else None
                ),
            ),
            ("Instrumental confirmado pela fonte", available.get("instrumental")),
            ("Marcador de trilha sonora", available.get("soundtrack")),
            ("Correspondência direta registrada", available.get("recording_match")),
            ("Dependência ausente", payload.get("dependency_missing")),
            ("Versão do formato da evidência", payload.get("_schema")),
            (
                "Identidade do cache confere com a faixa",
                (
                    payload["_identity"] == recording_key(track)
                    if payload.get("_identity")
                    else None
                ),
            ),
            (
                "Álbum do cache confere com o atual",
                payload["_album"] == track.album if "_album" in payload else None,
            ),
            ("Data da gravação", available.get("recording_date")),
            ("ID da gravação", available.get("recording_id")),
            ("ID do lançamento", available.get("release_id")),
            ("Título do lançamento", available.get("release_title")),
            ("ID do registro de letra", available.get("record_id")),
            ("Família de origem dos dados", available.get("source_family")),
            ("Conflito registrado pela fonte", available.get("conflict")),
            (
                "Observação",
                payload.get("reason") if provider != "discogs" or usable else None,
            ),
            (
                "Última tentativa",
                OUTCOMES.get(attempt.outcome, attempt.outcome) if attempt else None,
            ),
            (
                "Última tentativa em",
                timestamp(attempt.finished_at) if attempt else None,
            ),
            ("HTTP da última tentativa", attempt.http_status if attempt else None),
            ("Código do serviço", attempt.service_code if attempt else None),
            (
                "Duração da última tentativa (ms)",
                attempt.duration_ms if attempt else None,
            ),
            (
                "Requisições da última tentativa",
                attempt.request_count if attempt else None,
            ),
        ]
        if detailed
        else []
    )
    label = (
        "Correspondência válida"
        if state == "matched"
        else "Consulta interrompida" if state == "stopped" else SOURCE_STATES[state]
    )
    return {
        "provider": provider,
        "label": PROVIDER_NAMES[provider],
        "state": state,
        "state_label": label,
        "matched": matched,
        "usable": usable,
        "scope": scope,
        "scope_label": SCOPE_LABELS.get(scope, "Escopo não informado"),
        "failed": failed,
        "payload": available,
        "fields": [{"label": name, "value": display(value)} for name, value in fields],
        "url": public_link(evidence.url) if evidence else "",
        "last_at": (
            attempt.finished_at if attempt else evidence.fetched_at if evidence else ""
        ),
    }


def make_cells(values, origins):
    return {
        column["key"]: {
            "value": display(values.get(column["key"])),
            "present": values.get(column["key"]) not in (None, "", []),
            "origin": origins.get(column["key"]) or "Registro local",
        }
        for column in COLUMNS
    }


def build_row(
    track,
    evidence,
    attempts,
    genres,
    taxonomy_revision,
    fixed=None,
    *,
    as_of,
    detailed=False,
    render_cells=True,
    language_decision=None,
):
    saved = {item.provider: item for item in evidence}
    latest = {item.provider: item for item in attempts}
    sources = {
        name: source_view(
            track, name, saved.get(name), latest.get(name), as_of, detailed=detailed
        )
        for name in (
            *PROVIDERS,
            *(
                name
                for name in (
                    "wikidata",
                    "wikidata_direct",
                    "codex_language",
                    "vagalume_language",
                    "title_language",
                    "lyrics_semantic_review",
                    "alternative_language",
                    "spotify_id_language",
                    "primary_artist_language",
                    "genius_language",
                )
                if name in saved
            ),
        )
    }
    active_payloads = {
        name: source["payload"] for name, source in sources.items() if source["payload"]
    }
    language_sources = {
        name: payload["language"]
        for name, payload in active_payloads.items()
        if payload.get("language") not in (None, "und")
    }
    dates = {
        name: payload["recording_date"]
        for name, payload in active_payloads.items()
        if payload.get("recording_date")
    }
    conflicts = []
    if len(set(language_sources.values())) > 1:
        conflicts.append("Idiomas diferentes entre fontes")
    if any(payload.get("conflict") for payload in active_payloads.values()):
        conflicts.append("Conflito registrado pela fonte")
    if any(
        not (left.startswith(right) or right.startswith(left))
        for left, right in combinations(dates.values(), 2)
    ):
        conflicts.append("Datas externas divergentes")
    identifiers = {
        payload["recording_id"]
        for name, payload in active_payloads.items()
        if name in {"musicbrainz", "listenbrainz"} and payload.get("recording_id")
    }
    if len(identifiers) > 1:
        conflicts.append("IDs de gravação divergentes")
    if (
        track.language not in {"und", "mul", "pt"}
        and track.status == "suggested"
        and len(track.suggestions) > 1
    ):
        conflicts.append("Mais de um gênero sugerido")
    if (fixed or track.manual_language) and any(
        value != track.language for value in language_sources.values()
    ):
        conflicts.append("Idioma da evidência difere do valor preservado")
    album = saved.get("spotify-album")
    cover = (
        album.payload.get("image", "")
        if album and album.payload.get("album", track.album) == track.album
        else ""
    )
    genre = genres.get(track.genre_id)
    primary = genres.get(genre.dominant) if genre and genre.dominant else genre
    date_origin = (
        "Correção manual"
        if track.manual_date
        else (
            "Gravação externa · decisão fixada"
            if fixed and track.recording_date
            else (
                "Gravação externa"
                if track.recording_date
                else "Álbum · provisória" if track.album_date else None
            )
        )
    )
    matching_languages = [
        PROVIDER_NAMES[name]
        for name, value in language_sources.items()
        if value == track.language
    ]
    language_origin = (
        "Confirmado por você"
        if track.manual_language or track.status == "confirmed"
        else (
            " / ".join(matching_languages)
            if matching_languages
            else "Decisão fixada" if fixed else None
        )
    )
    resolved = resolve_language(track, evidence, as_of=as_of)
    if (
        not track.manual_language
        and track.status != "confirmed"
        and resolved.language == track.language
        and track.language != "und"
    ):
        language_origin = resolved.origin
    if language_decision and language_decision.language == track.language:
        language_origin = language_decision.origin
    direct_tags = {
        name: (
            source["payload"].get("tags", []) if source["scope"] == "recording" else []
        )
        for name, source in sources.items()
    }
    values = {
        "title": track.title,
        "artists": track.artist_names,
        "album": track.album,
        "duration": (
            f"{track.duration_ms // 60000}:{(track.duration_ms // 1000) % 60:02}"
            if track.duration_ms
            else None
        ),
        "duration_ms": track.duration_ms,
        "isrc": track.isrc,
        "uri": track.uri,
        "album_id": track.album_id,
        "artist_ids": [credit["id"] for credit in track.artists if credit.get("id")],
        "cover": cover,
        "playable": track.playable,
        "local": track.local,
        "release_date": track.release_date,
        "date_origin": date_origin,
        "album_date": track.album_date,
        "recording_date": track.recording_date,
        "manual_date": track.manual_date,
        "imported_at": timestamp(track.imported_at),
        "liked_at": timestamp(track.liked_at),
        "language": LANGUAGES.get(track.language, track.language),
        "language_code": track.language,
        "language_origin": language_origin,
        "language_state": (
            STATE_LABELS.get(language_decision.state) if language_decision else None
        ),
        "language_rules_version": (
            language_decision.rules_version if language_decision else None
        ),
        "manual_language": LANGUAGES.get(track.manual_language, track.manual_language),
        "genre": genre.name if genre else None,
        "genre_id": track.genre_id,
        "primary_genre": primary.name if primary else None,
        "subgenre": genre.name if genre and genre.parents else None,
        "status": CLASSIFICATION_LABELS.get(track.status, track.status),
        "suggestions": [genres[key].name for key in track.suggestions if key in genres],
        "reason": track.reason,
        "soundtrack_album": (
            album.payload.get("soundtrack")
            if album and album.payload.get("album", track.album) == track.album
            else None
        ),
        "review_result": {"correct": "Correta", "corrected": "Corrigida"}.get(
            track.review_result, track.review_result
        ),
        "reviewed_at": timestamp(track.reviewed_at),
        "classified_at": timestamp(track.classified_at),
        "classification_revision": track.classification_revision or None,
        "fixed": bool(fixed or track.status == "confirmed"),
        "fixed_at": (
            timestamp(fixed.created_at)
            if fixed
            else timestamp(track.reviewed_at) if track.status == "confirmed" else None
        ),
        "engine_version": fixed.engine_version if fixed else None,
        "input_hash": fixed.input_hash if fixed else None,
        "lastfm_tags": direct_tags["lastfm"],
        "musicbrainz_tags": direct_tags["musicbrainz"],
        "listenbrainz_tags": direct_tags["listenbrainz"],
        "album_tags": [
            f"{PROVIDER_NAMES[name]}: {', '.join(payload['album_tags'])}"
            for name, payload in active_payloads.items()
            if payload.get("album_tags")
        ],
        "artist_tags": [
            f"{PROVIDER_NAMES[name]}: {', '.join(payload['artist_tags'])}"
            for name, payload in active_payloads.items()
            if payload.get("artist_tags")
        ],
        "source_languages": {
            PROVIDER_NAMES[name]: LANGUAGES.get(value, value)
            for name, value in language_sources.items()
        },
        "source_dates": {PROVIDER_NAMES[name]: value for name, value in dates.items()},
        "conflicts": conflicts,
        "matched_sources": f"{sum(source['state'] == 'matched' for source in sources.values())}/{len(sources)}",
        "mbid": active_payloads.get("musicbrainz", {}).get("recording_id"),
        "discogs_id": active_payloads.get("discogs", {}).get("release_id"),
        "lrclib_id": active_payloads.get("lrclib", {}).get("record_id"),
        "last_checked": timestamp(
            max((source["last_at"] for source in sources.values()), default="")
        ),
        **{
            name
            + "_status": source["state_label"]
            + (" · " + source["scope_label"] if source["state"] == "matched" else "")
            + (" · última consulta falhou" if source["failed"] else "")
            for name, source in sources.items()
        },
    }
    origins = {key: "Biblioteca importada" for key, _ in FIELD_GROUPS["identity"]}
    origins.update({key: "Serviços externos" for key, _ in FIELD_GROUPS["tags"]})
    origins.update({key: "Consultas salvas" for key, _ in FIELD_GROUPS["services"]})
    origins.update(
        {key: "Classificador local" for key, _ in FIELD_GROUPS["classification"]}
    )
    origins.update(
        {
            "language": language_origin,
            "release_date": date_origin,
            "album_date": "Biblioteca importada",
            "recording_date": "Gravação externa",
            "manual_date": "Correção manual",
            "manual_language": "Confirmação manual",
            "lastfm_tags": "Last.fm · faixa",
            "musicbrainz_tags": "MusicBrainz · faixa",
            "listenbrainz_tags": "ListenBrainz · faixa",
            "album_tags": "Álbum · contexto",
            "artist_tags": "Artista · contexto",
            "genre": (
                "Confirmação manual"
                if track.status == "confirmed"
                else "Decisão fixada" if fixed else "Classificador local"
            ),
            "primary_genre": "Classificação da faixa e pai dominante",
            "subgenre": "Classificação da faixa",
            "soundtrack_album": "Álbum importado · marcador textual",
        }
    )
    cells = make_cells(values, origins) if render_cells else {}
    metadata_missing = [
        key
        for key in (
            "title",
            "artists",
            "album",
            "duration",
            "isrc",
            "album_date",
            "cover",
        )
        if not values[key]
    ]
    missing = {
        "metadata": bool(metadata_missing),
        "isrc": not track.isrc,
        "cover": not cover,
        "recording_date": not track.recording_date,
        "language": track.language in {"und", "mul", "pt"},
        "genre": not catalogued(track, genres, taxonomy_revision),
        "lastfm_tags": not direct_tags["lastfm"],
        "mbid": not values["mbid"],
        "conflicts": bool(conflicts),
    }
    return {
        "track": track,
        "cells": cells,
        "values": values,
        "origins": origins,
        "sources": sources,
        "cover": cover,
        "missing": missing,
        "metadata_missing": metadata_missing,
        "conflicts": conflicts,
        "matched_count": sum(
            source["state"] == "matched" for source in sources.values()
        ),
        "failed": any(
            source["failed"] or source["state"] == "error"
            for source in sources.values()
        ),
        "updated_key": max(
            (source["last_at"] for source in sources.values()), default=""
        ),
    }


def source_matches(source, state):
    if state == "all":
        return True
    if state == "error":
        return source["failed"] or source["state"] == "error"
    if state == "recording":
        return source["state"] == "matched" and source["scope"] == "recording"
    if state == "context":
        return source["state"] == "matched" and source["scope"] in {"release", "artist"}
    return source["state"] == state
