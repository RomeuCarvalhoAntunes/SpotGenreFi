"""Uso determinístico das tags; preserva o dado original e separa seus papéis."""

import re

from app.taxonomy import normalize

TAG_USES = {
    "all": "Todos os usos",
    "genre": "Gênero com correspondência ativa",
    "candidate": "Possível gênero · revisar correspondência",
    "language": "Idioma ou origem · fora dos gêneros",
    "date": "Época · fora dos gêneros",
    "context": "Descrição ou preferência · fora dos gêneros",
    "unknown": "Não reconhecida · revisar",
    "ignored": "Ignorada pela sua regra",
}

LANGUAGE_TAGS = {
    "brazil",
    "brasil",
    "brazilian",
    "brasileiro",
    "brasileira",
    "brazilian music",
    "portuguese",
    "portugues",
    "portuguese language",
    "portugues brasileiro",
    "english",
    "english language",
    "ingles",
    "spanish",
    "espanhol",
    "french",
    "frances",
    "german",
    "alemao",
    "italian",
    "italiano",
    "japanese",
    "japones",
    "korean",
    "coreano",
    "american",
    "british",
    "canadian",
    "australian",
    "argentinian",
    "mexican",
    "swedish",
    "finnish",
    "norwegian",
}
CONTEXT_TAGS = {
    "female vocalists",
    "male vocalists",
    "female vocalist",
    "male vocalist",
    "female vocals",
    "male vocals",
    "vocal",
    "vocals",
    "instrumental",
    "live",
    "cover",
    "covers",
    "remix",
    "remixes",
    "acoustic",
    "acustico",
    "favorites",
    "favourites",
    "favorite",
    "favourite",
    "seen live",
    "love",
    "beautiful",
    "awesome",
    "good",
    "cool",
    "chill",
    "relax",
    "relaxing",
    "happy",
    "sad",
    "melancholic",
    "energetic",
    "summer",
    "party",
    "workout",
    "danceable",
    "nostalgia",
    "nostalgic",
    "spotify",
    "my music",
    "all",
    "singer songwriter",
    "singer-songwriter",
    "soundtrack",
    "soundtracks",
}


def metadata_use(tag):
    """Somente termos exatos conhecidos; compostos como brazilian rock são mantidos."""
    key = normalize(tag)
    if key in LANGUAGE_TAGS:
        return "language"
    if re.fullmatch(r"(?:19|20)\d{2}(?:s|'s)?|\d{2}(?:s|'s)|(?:19|20)\d0s?", key):
        return "date"
    if key in CONTEXT_TAGS:
        return "context"
    return None


def tag_use(tag, *, existing=(), family=(), proposal=None, draft=None):
    if draft and draft.get("mode") == "ignore":
        return "ignored"
    auxiliary = metadata_use(tag)
    if auxiliary:
        return auxiliary
    if existing or family:
        return "genre"
    if (proposal or {}).get("genre_targets") or (draft or {}).get("genre_ids"):
        return "candidate"
    return "unknown"


def genre_terms(tags):
    """Remove metadados auxiliares do classificador, sem apagar a evidência."""
    return {normalize(tag) for tag in tags if metadata_use(tag) is None}
