from datetime import date

from lingua import Language

ACCEPTED = {"automatic", "confirmed"}
LANGUAGES = {
    "pt-BR": "Português brasileiro",
    "pt": "Português · variante incerta",
    "en": "Inglês",
    "es": "Espanhol",
    "zxx": "Instrumental",
    "mul": "Idiomas equilibrados",
    "und": "Não identificado",
    "fr": "Francês",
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
            or not node["children"]
            or len(node["children"]) > 50
        ):
            raise ValueError(
                "Cada grupo precisa de 1 a 50 condições e modo todas ou qualquer."
            )
        for child in node["children"]:
            validate_rules(child, genres, depth + 1)
        return
    field = node.get("field")
    value = node.get("value")
    if field in ("genre", "subgenre"):
        if not isinstance(value, str) or value not in genres or genres[value].archived:
            raise ValueError("Selecione um gênero ativo nas condições.")
        if field == "subgenre" and not genres[value].parents:
            raise ValueError("A condição de subgênero exige uma variação.")
    elif field == "language":
        if not isinstance(value, str) or value not in LANGUAGES:
            raise ValueError("Idioma inválido na regra.")
    elif field == "year":
        if (
            not isinstance(value, list)
            or len(value) != 2
            or any(type(year) is not int or not 1 <= year <= 9999 for year in value)
            or value[0] > value[1]
        ):
            raise ValueError("Informe um intervalo de anos válido.")
    else:
        raise ValueError("Os filtros disponíveis são gênero, subgênero, ano e idioma.")


def matches(track, node, genres):
    if "mode" in node:
        results = (matches(track, child, genres) for child in node["children"])
        return all(results) if node["mode"] == "all" else any(results)
    field, value = node["field"], node["value"]
    if field in ("genre", "subgenre"):
        return value in memberships(track.genre_id, genres)
    if field == "language":
        return track.language == value
    if not track.release_date:
        return False
    year = int(track.release_date[:4])
    return value[0] <= year <= value[1]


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


def playlist_tracks(tracks, rules, genres, taxonomy_revision=None):
    selected = [
        track
        for track in tracks
        if publicable(track, genres, taxonomy_revision)
        and matches(track, rules, genres)
    ]
    return sorted(
        selected,
        key=lambda track: (
            track.release_date.ljust(10, "0"),
            track.title.casefold(),
            track.uri,
        ),
        reverse=True,
    )
