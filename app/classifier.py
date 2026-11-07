"""Local, inspectable classifier. Only user-confirmed labels are training truth."""

import json
from collections import Counter

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, precision_score
from sklearn.model_selection import train_test_split
from sklearn.pipeline import make_pipeline

from .db import active_tracks, audit, set_setting
from .domain import parse_json, validate_labels


def feature_text(track, sources=()):
    tags = parse_json(track["mb_genres_json"], [])
    parts = [track["name"], track["artist"], track["album"], " ".join(tags) * 2, " ".join(sorted(sources))]
    return " | ".join(str(p or "") for p in parts)


def _source_names(db):
    result = {}
    for row in db.execute("SELECT track_uri,source_name FROM sources WHERE kind='playlist'"):
        result.setdefault(row["track_uri"], set()).add(row["source_name"])
    return result


def _binary_models(texts, labels, candidates):
    models = {}
    for slug in candidates:
        targets = [int(slug in group) for group in labels]
        positives = sum(targets)
        if positives < 5 or len(targets) - positives < 5:
            continue
        model = make_pipeline(TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 5)),
                              LogisticRegression(max_iter=1000, class_weight="balanced"))
        model.fit(texts, targets)
        models[slug] = model
    return models


def _external_suggestions(db, tracks, genres):
    """MusicBrainz tags are only leads; they never approve a user label."""
    changed = 0
    for track in tracks:
        if track["status"] == "confirmed" or track["suggested_primary"]:
            continue
        tags = {str(t).casefold().strip() for t in parse_json(track["mb_genres_json"], [])}
        if not tags:
            continue
        hits = []
        for slug, genre in genres.items():
            names = {genre["name"].casefold(), *(s.casefold() for s in parse_json(genre["synonyms_json"], []))}
            if tags & names:
                hits.append(slug)
        subgenres = [slug for slug in hits if genres[slug]["kind"] == "subgenre"]
        primaries = [slug for slug in hits if genres[slug]["kind"] == "primary"]
        inherited = {genres[slug]["dominant_parent"] for slug in subgenres if genres[slug]["dominant_parent"]}
        candidates = set(primaries) | inherited
        if len(candidates) != 1:
            continue
        primary = candidates.pop()
        secondary = [slug for slug in primaries if slug != primary]
        subgenres = [slug for slug in subgenres if genres[slug]["dominant_parent"] == primary]
        db.execute("""UPDATE tracks SET suggested_primary=?,suggested_secondaries_json=?,
            suggested_subgenres_json=?,model_confidence=? WHERE spotify_uri=?""",
            (primary, json.dumps(secondary), json.dumps(subgenres), 0.5, track["spotify_uri"]))
        changed += 1
    return changed


def run_classifier(db):
    tracks = active_tracks(db)
    genres = {r["slug"]: dict(r) for r in db.execute("SELECT * FROM genres")}
    source_names = _source_names(db)
    labeled = [t for t in tracks if t["status"] == "confirmed" and t["primary_genre"] in genres]
    counts = Counter(t["primary_genre"] for t in labeled)
    if len(labeled) < 12 or len(counts) < 2:
        external = _external_suggestions(db, tracks, genres)
        return {"error": f"{external} sugestões por tags externas. Confirme ao menos 12 faixas em dois gêneros para treinar o modelo local.",
                "confirmed": len(labeled), "by_genre": dict(counts), "external_suggestions": external}
    texts = [feature_text(t, source_names.get(t["spotify_uri"], ())) for t in labeled]
    labels = [t["primary_genre"] for t in labeled]
    metrics = {"confirmed": len(labeled), "by_genre": dict(counts), "validation": "insufficient"}
    auto_classes = set()
    if len(labeled) >= 30 and min(counts.values()) >= 3 and len(labeled) // 4 >= len(counts):
        train_x, test_x, train_y, test_y = train_test_split(texts, labels, test_size=0.25,
                                                            random_state=42, stratify=labels)
        validator = make_pipeline(TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 5)),
                                  LogisticRegression(max_iter=1000, class_weight="balanced"))
        validator.fit(train_x, train_y)
        predicted = validator.predict(test_x)
        classes = sorted(counts)
        precisions = precision_score(test_y, predicted, labels=classes, average=None, zero_division=0)
        per_class = {slug: round(float(value), 3) for slug, value in zip(classes, precisions)}
        metrics.update({"validation": "holdout_25_percent", "accuracy": round(float(accuracy_score(test_y, predicted)), 3),
                        "precision_by_genre": per_class})
        predicted_counts = Counter(predicted)
        auto_classes = {slug for slug, value in per_class.items() if value >= 0.95 and predicted_counts[slug] >= 3}
    model = make_pipeline(TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 5)),
                          LogisticRegression(max_iter=1000, class_weight="balanced"))
    model.fit(texts, labels)
    secondary_labels = [set(parse_json(t["secondary_genres_json"], [])) for t in labeled]
    subgenre_labels = [set(parse_json(t["subgenres_json"], [])) for t in labeled]
    secondary_models = _binary_models(texts, secondary_labels, [g for g in genres if genres[g]["kind"] == "primary"])
    subgenre_models = _binary_models(texts, subgenre_labels, [g for g in genres if genres[g]["kind"] == "subgenre"])
    changed, auto = 0, 0
    for track in tracks:
        if track["status"] == "confirmed":
            continue
        text = feature_text(track, source_names.get(track["spotify_uri"], ()))
        probabilities = model.predict_proba([text])[0]
        best_index = int(probabilities.argmax())
        primary = str(model.classes_[best_index])
        confidence = float(probabilities[best_index])
        secondary = [slug for slug, binary in secondary_models.items()
                     if slug != primary and float(binary.predict_proba([text])[0][1]) >= 0.75]
        subgenres = [slug for slug, binary in subgenre_models.items()
                     if float(binary.predict_proba([text])[0][1]) >= 0.75
                     and genres[slug]["dominant_parent"] == primary]
        try:
            validate_labels(primary, secondary, subgenres, genres)
        except ValueError:
            secondary, subgenres = [], []
        can_auto = primary in auto_classes and confidence >= 0.9
        db.execute("""
        UPDATE tracks SET suggested_primary=?,suggested_secondaries_json=?,suggested_subgenres_json=?,
            model_confidence=?,status=?,primary_genre=CASE WHEN ? THEN ? ELSE primary_genre END,
            secondary_genres_json=CASE WHEN ? THEN ? ELSE secondary_genres_json END,
            subgenres_json=CASE WHEN ? THEN ? ELSE subgenres_json END
        WHERE spotify_uri=?
        """, (primary, json.dumps(secondary), json.dumps(subgenres), confidence,
              "auto" if can_auto else "pending", int(can_auto), primary,
              int(can_auto), json.dumps(secondary), int(can_auto), json.dumps(subgenres), track["spotify_uri"]))
        changed += 1
        auto += int(can_auto)
    metrics.update({"suggested": changed, "auto_accepted": auto, "auto_classes": sorted(auto_classes)})
    set_setting(db, "model_metrics", json.dumps(metrics, ensure_ascii=False))
    audit(db, "classifier", metrics)
    return metrics
