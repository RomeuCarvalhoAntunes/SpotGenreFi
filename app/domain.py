from datetime import date
import math

from lingua import Language

ACCEPTED = {"automatic", "confirmed"}
LANGUAGES = {
    "pt-BR": "Português brasileiro",
    "pt": "Português · variante incerta",
    "pt-PT": "Português europeu",
    "en": "Inglês",
    "es": "Espanhol",
    "zxx": "Instrumental",
    "mul": "Idiomas equilibrados",
    "und": "Não identificado",
    "fr": "Francês",
    "haw": "Havaiano",
    "de": "Alemão",
    "it": "Italiano",
    "ja": "Japonês",
    "ko": "Coreano",
    "zh": "Chinês",
    "ar": "Árabe",
    "ru": "Russo",
    "hi": "Hindi",
    "pl": "Polonês",
}
for language in Language.all():
    if language.iso_code_639_1 is not None:
        LANGUAGES.setdefault(
            language.iso_code_639_1.name.lower(), language.name.title()
        )


def memberships(genre_id, genres) -> set[str]:
    genre = genres.get(genre_id)
    if genre is None:
        return set()
    return {genre.id} | ({genre.dominant} if genre.dominant else set())


def eligible(genre, language: str) -> bool:
    return "*" in genre.languages or language in genre.languages


def validate_profile(profile, genres):
    if not profile.name.strip() or len(profile.name) > 120:
        raise ValueError("Informe um nome de até 120 caracteres.")
    if not profile.languages or any(
        code not in LANGUAGES and code != "*" for code in profile.languages
    ):
        raise ValueError("Selecione os idiomas elegíveis.")
    if profile.parents:
        if profile.dominant not in profile.parents:
            raise ValueError("O pai dominante precisa pertencer aos pais selecionados.")
        for parent_id in profile.parents:
            parent = genres.get(parent_id)
            if (
                parent is None
                or parent.id == profile.id
                or parent.parents
                or parent.archived
            ):
                raise ValueError("Os pais precisam ser gêneros principais ativos.")
        dominant = genres[profile.dominant]
        if "*" not in dominant.languages and not set(profile.languages) <= set(
            dominant.languages
        ):
            raise ValueError(
                "Os idiomas do subgênero precisam ser elegíveis para o pai dominante."
            )
    elif profile.dominant:
        raise ValueError("Gênero principal deve ter pai dominante vazio.")
    if (
        any(
            item.id != profile.id and profile.id in item.parents
            for item in genres.values()
        )
        and profile.parents
    ):
        raise ValueError("Um gênero com filhos precisa permanecer principal.")


def validate_date(value: str):
    if not value:
        return
    try:
        if len(value) == 4:
            date(int(value), 1, 1)
        elif len(value) == 7:
            date.fromisoformat(value + "-01")
        elif len(value) == 10:
            date.fromisoformat(value)
        else:
            raise ValueError()
    except ValueError:
        raise ValueError(
            "Use uma data válida no formato AAAA, AAAA-MM ou AAAA-MM-DD."
        ) from None


def validate_rules(node, genres, depth=0):
    if depth > 6 or not isinstance(node, dict):
        raise ValueError("As regras aceitam até seis níveis de grupos.")
    if "mode" in node:
        if (
            node["mode"] not in ("all", "any")
            or not isinstance(node.get("children"), list)
            or (not node["children"] and (depth or node["mode"] != "all"))
            or len(node["children"]) > 50
        ):
            raise ValueError(
                "Use grupos todas ou qualquer, com até 50 condições; apenas a inclusão principal pode ficar vazia."
            )
        for child in node["children"]:
            validate_rules(child, genres, depth + 1)
        return
    field = node.get("field")
    value = node.get("value")
    allowed_ops = {"is", "is_not"}
    if field in ("genre", "subgenre"):
        if not isinstance(value, str) or value not in genres or genres[value].archived:
            raise ValueError("Selecione um gênero ativo nas condições.")
        if field == "subgenre" and not genres[value].parents:
            raise ValueError("A condição de subgênero exige uma variação.")
    elif field == "language":
        if not isinstance(value, str) or value not in LANGUAGES:
            raise ValueError("Idioma inválido na regra.")
    elif field == "year":
        allowed_ops = {"between", "not_between"}
        if (
            not isinstance(value, list)
            or len(value) != 2
            or any(type(year) is not int or not 1 <= year <= 9999 for year in value)
            or value[0] > value[1]
        ):
            raise ValueError("Informe um intervalo de anos válido.")
    elif field in ("title", "artist", "album"):
        allowed_ops = {"contains", "not_contains", "is", "is_not"}
        if not isinstance(value, str) or not value.strip() or len(value) > 500:
            raise ValueError("Informe um texto de até 500 caracteres no filtro.")
    elif field == "duration":
        allowed_ops = {"between", "not_between"}
        if (
            not isinstance(value, list)
            or len(value) != 2
            or any(
                type(number) not in (int, float)
                or not math.isfinite(number)
                or not 0 <= number <= 1440
                for number in value
            )
            or value[0] > value[1]
        ):
            raise ValueError("Informe uma duração entre 0 e 1440 minutos.")
    elif field == "liked":
        if type(value) is not bool:
            raise ValueError("Selecione sim ou não para músicas curtidas.")
    elif field == "status":
        if not isinstance(value, str) or value not in ACCEPTED:
            raise ValueError("Selecione classificação automática ou confirmada.")
    elif field == "source":
        if not isinstance(value, str) or not value.strip() or len(value) > 200:
            raise ValueError("Selecione uma origem importada.")
    else:
        raise ValueError("Filtro de playlist desconhecido.")
    default_op = (
        "between"
        if field in ("year", "duration")
        else "contains" if field in ("title", "artist", "album") else "is"
    )
    if (
        not isinstance(node.get("op", default_op), str)
        or node.get("op", default_op) not in allowed_ops
    ):
        raise ValueError("Operador inválido para este filtro.")


def matches(track, node, genres, sources=None):
    if "mode" in node:
        results = (matches(track, child, genres, sources) for child in node["children"])
        return all(results) if node["mode"] == "all" else any(results)
    field, value = node["field"], node["value"]
    if field in ("genre", "subgenre"):
        result = value in memberships(track.genre_id, genres)
    elif field == "language":
        result = track.language == value
    elif field in ("year", "duration"):
        if field == "year":
            if not track.release_date:
                return False
            number = int(track.release_date[:4])
        else:
            if not track.duration_ms:
                return False
            number = track.duration_ms / 60000
        result = value[0] <= number <= value[1]
    elif field in ("title", "artist", "album"):
        from app.taxonomy import normalize

        values = (
            [credit.get("name", "") for credit in track.artists]
            if field == "artist"
            else [getattr(track, field)]
        )
        term = normalize(value.strip())
        if node.get("op", "contains") in ("is", "is_not"):
            result = any(normalize(item) == term for item in values)
        else:
            result = any(term in normalize(item) for item in values)
    elif field == "liked":
        result = ("liked" in (sources or {}).get(track.uri, set())) == value
    elif field == "source":
        result = value in (sources or {}).get(track.uri, set())
    elif field == "status":
        result = track.status == value
    else:
        return False
    return (
        not result
        if node.get("op") in ("is_not", "not_contains", "not_between")
        else result
    )


def catalogued(track, genres, taxonomy_revision=None):
    genre = genres.get(track.genre_id)
    if track.status not in ACCEPTED or genre is None or genre.archived:
        return False
    if genre.dominant and genres[genre.dominant].archived:
        return False
    if (
        taxonomy_revision is not None
        and track.status == "automatic"
        and track.classification_revision != taxonomy_revision
    ):
        return False
    return True


def publicable(track, genres, taxonomy_revision=None):
    return (
        track.playable
        and not track.local
        and catalogued(track, genres, taxonomy_revision)
    )


def playlist_tracks(tracks, rules, genres, taxonomy_revision=None, sources=None):
    from app.playlist_builder import assemble

    return assemble(tracks, rules, genres, taxonomy_revision, sources).tracks
