"""Data-only rule AST for smart playlists. No eval or SQL interpolation."""

import json
from .domain import memberships, normalized_date, release_date, parse_json, valid_partial_date


FIELDS = {"genre", "primary_genre", "subgenre", "region", "language", "release_date", "version_type", "liked", "artist"}
OPERATORS = {"eq", "neq", "gte", "lte", "contains"}


def validate_rule(rule, depth=0):
    if depth > 6:
        raise ValueError("A regra excede seis níveis de grupos.")
    if not isinstance(rule, dict):
        raise ValueError("Regra inválida.")
    if "op" in rule:
        if rule["op"] not in ("and", "or") or not isinstance(rule.get("children"), list) or not rule["children"]:
            raise ValueError("Grupo precisa de E/OU e ao menos uma condição.")
        for child in rule["children"]:
            validate_rule(child, depth + 1)
        return
    if rule.get("field") not in FIELDS or rule.get("operator") not in OPERATORS or not isinstance(rule.get("value"), (str, bool)):
        raise ValueError("Condição inválida.")
    if rule["field"] == "liked" and rule["operator"] not in ("eq", "neq"):
        raise ValueError("Curtida só aceita igual ou diferente.")
    if rule["operator"] in ("gte", "lte") and rule["field"] != "release_date":
        raise ValueError("Maior/menor só se aplica à data.")
    if rule["field"] == "release_date" and (not rule["value"] or not valid_partial_date(str(rule["value"]))):
        raise ValueError("Data da regra inválida.")


def matches(rule, track, genres):
    if "op" in rule:
        children = [matches(child, track, genres) for child in rule["children"]]
        return all(children) if rule["op"] == "and" else any(children)
    field, operator, expected = rule["field"], rule["operator"], rule["value"]
    if field == "genre":
        actual = memberships(track, genres)
    elif field == "subgenre":
        actual = set(parse_json(track["subgenres_json"], []))
    elif field == "liked":
        actual = bool(track["liked_at"])
        expected = expected is True or str(expected).lower() == "true"
    elif field == "release_date":
        actual = release_date(track)
        if operator in ("gte", "lte"):
            expected = normalized_date(str(expected))
    else:
        actual = track[field] or ""
    if operator == "eq":
        if field == "release_date":
            return bool(actual and actual.startswith(str(expected)))
        return expected in actual if isinstance(actual, set) else actual == expected
    if operator == "neq":
        if field == "release_date":
            return not actual or not actual.startswith(str(expected))
        return expected not in actual if isinstance(actual, set) else actual != expected
    if operator == "contains":
        return str(expected).casefold() in str(actual).casefold()
    if not actual:
        return False
    return actual >= expected if operator == "gte" else actual <= expected


def select_tracks(rule, tracks, genres):
    validate_rule(rule)
    selected = [t for t in tracks if matches(rule, t, genres)]
    return sorted(selected, key=lambda t: (release_date(t) or "0000-00-00", t["spotify_uri"]), reverse=True)


def all_membership_rule(slug):
    return {"field": "genre", "operator": "eq", "value": slug}


def mentions_genre(rule, slug):
    """Whether a playlist explicitly represents a genre, not just a broad filter."""
    if "op" in rule:
        return any(mentions_genre(child, slug) for child in rule["children"])
    return rule.get("field") in ("genre", "primary_genre", "subgenre") and rule.get("operator") == "eq" and rule.get("value") == slug
