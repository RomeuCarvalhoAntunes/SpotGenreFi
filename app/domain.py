import json
import re
import unicodedata
from datetime import date


VERSION_TYPES = ("original", "remix", "ao_vivo", "acustica", "remaster", "cover", "outra")
REGIONS = ("brasileira", "latina", "internacional", "mista", "instrumental", "outra")


def slugify(value):
    value = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode().lower()
    return re.sub(r"-+", "-", re.sub(r"[^a-z0-9]+", "-", value)).strip("-")


def infer_version(title):
    title = title.casefold()
    for pattern, category in (
        (r"\bremix\b|\bedit\b|\brework\b", "remix"),
        (r"\blive\b|ao vivo", "ao_vivo"),
        (r"acoustic|acústic|acustic|unplugged", "acustica"),
        (r"remaster", "remaster"),
        (r"\bcover\b", "cover"),
    ):
        if re.search(pattern, title):
            return category
    return "original"


def parse_json(value, default):
    try:
        return json.loads(value) if isinstance(value, str) else value
    except (TypeError, ValueError):
        return default


def normalized_date(value):
    if not value or not valid_partial_date(value):
        return None
    if re.fullmatch(r"\d{4}", value):
        return value + "-01-01"
    if re.fullmatch(r"\d{4}-\d{2}", value):
        return value + "-01"
    return value if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value) else None


def valid_partial_date(value):
    if not value:
        return True
    try:
        parts = [int(p) for p in value.split("-")]
        if not 1 <= len(parts) <= 3 or len(value.split("-")[0]) != 4:
            return False
        date(parts[0], parts[1] if len(parts) > 1 else 1, parts[2] if len(parts) > 2 else 1)
        return bool(re.fullmatch(r"\d{4}(-\d{2}(-\d{2})?)?", value))
    except ValueError:
        return False


def release_date(track):
    return normalized_date(track["release_date_override"] or track["mb_release_date"] or track["album_release_date"])


def memberships(track, genre_definitions):
    """Only explicit secondary genres add a second parent playlist."""
    primary = track["primary_genre"]
    secondary = parse_json(track["secondary_genres_json"], [])
    subgenres = parse_json(track["subgenres_json"], [])
    result = set(([primary] if primary else []) + secondary + subgenres)
    for sub_slug in subgenres:
        sub = genre_definitions.get(sub_slug)
        if sub and sub["dominant_parent"]:
            result.add(sub["dominant_parent"])
    return result


def validate_labels(primary, secondary, subgenres, genre_definitions):
    if primary not in genre_definitions or genre_definitions[primary]["kind"] != "primary":
        raise ValueError("Escolha exatamente um gênero principal válido.")
    for slug in secondary:
        if slug not in genre_definitions or genre_definitions[slug]["kind"] != "primary":
            raise ValueError(f"Gênero secundário inválido: {slug}")
    if primary in secondary:
        raise ValueError("O gênero principal não pode ser repetido como secundário.")
    for slug in subgenres:
        sub = genre_definitions.get(slug)
        if not sub or sub["kind"] != "subgenre":
            raise ValueError(f"Subgênero inválido: {slug}")
        if sub["dominant_parent"] and sub["dominant_parent"] != primary:
            raise ValueError(f"{sub['name']} exige {sub['dominant_parent']} como gênero principal.")


def guess_region(language):
    return {"en": "internacional", "eng": "internacional", "es": "latina", "spa": "latina",
            "pt": "brasileira", "por": "brasileira", "mul": "mista", "zxx": "instrumental"}.get(language)
