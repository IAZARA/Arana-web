from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
import hashlib
import math
import sqlite3
from typing import Any

from .db import json_dumps, json_loads
from .rules import normalize_text, split_keywords
from .scraper import ExtractedArticle


MODEL_META_KEY = "local_learning_model"
MODEL_SCHEMA_VERSION = 2
MODEL_VERSION = "arana-web-local-learning-v3"
MODEL_ALGORITHM = "hybrid_tfidf_domain_and_multinomial_nb"
MIN_EXAMPLES_PER_CLASS = 5
MIN_HISTORIC_EXAMPLES = 3
ALPHA = 1.0
MAX_PREFERENCE_FEATURES = 4000
MAX_DOMAIN_FEATURES = 5000

STOPWORDS = {
    "ante",
    "aqui",
    "cada",
    "como",
    "com",
    "con",
    "contra",
    "das",
    "del",
    "desde",
    "dos",
    "durante",
    "ela",
    "ele",
    "ellas",
    "ellos",
    "entre",
    "era",
    "esta",
    "este",
    "estos",
    "fue",
    "foram",
    "haber",
    "hacia",
    "hasta",
    "las",
    "los",
    "mas",
    "mais",
    "para",
    "pero",
    "por",
    "que",
    "sem",
    "sin",
    "sobre",
    "sus",
    "the",
    "una",
    "uno",
    "varios",
}


def train_learning_model(conn: sqlite3.Connection) -> dict[str, Any]:
    human_rows = conn.execute(
        """
        SELECT title, description, body_text, keywords, status
        FROM articles
        WHERE status IN ('accepted', 'rejected')
          AND imported_from_excel = 0
          AND COALESCE(decision_reason_code, '') <> 'duplicate'
        ORDER BY decision_at DESC, id DESC
        LIMIT 2500
        """
    ).fetchall()
    historic_rows = conn.execute(
        """
        SELECT title, description, keywords
        FROM articles
        WHERE status = 'historic'
        ORDER BY id DESC
        LIMIT 5000
        """
    ).fetchall()
    examples = [_row_to_example(row) for row in human_rows]
    historic_examples = [_sqlite_row_to_dict(row) for row in historic_rows]
    model = build_learning_model(examples, historic_examples=historic_examples)
    conn.execute(
        """
        INSERT INTO meta(key, value) VALUES(?, ?)
        ON CONFLICT(key) DO UPDATE SET value = excluded.value
        """,
        (MODEL_META_KEY, json_dumps(model)),
    )
    # A freshly trained model invalidates every score produced by an older
    # vocabulary. The explicit scoring pass fills them again atomically.
    conn.execute(
        """
        UPDATE articles
        SET learning_score = NULL, learning_label = NULL, learning_reason = NULL,
            learning_model_version = NULL, learning_reliability = NULL, learning_scored_at = NULL
        WHERE status = 'pending'
        """
    )
    return model_summary(model)


def load_learning_model(conn: sqlite3.Connection) -> dict[str, Any] | None:
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (MODEL_META_KEY,)).fetchone()
    if not row:
        return None
    model = json_loads(row["value"], None)
    return model if _is_valid_model(model) else None


def model_summary(model: dict[str, Any] | None) -> dict[str, Any]:
    if not model or not _is_valid_model(model):
        return {
            "ready": False,
            "version": MODEL_VERSION,
            "schema_version": MODEL_SCHEMA_VERSION,
            "score_kind": "unavailable",
            "probability_ready": False,
            "historic_examples": 0,
            "reliability": _empty_reliability(),
            "validation": _empty_validation(),
            "message": "Todavia no hay un modelo local v2 entrenado.",
            "examples": 0,
            "accepted_examples": 0,
            "rejected_examples": 0,
            "vocabulary_size": 0,
            "domain_vocabulary_size": 0,
            "review_progress": _review_progress(0, 0),
        }

    labels = model["labels"]
    accepted = int(labels["accepted"]["examples"])
    rejected = int(labels["rejected"]["examples"])
    historic = int(model.get("historic_examples") or 0)
    probability_ready = bool(model.get("probability_ready"))
    ready = bool(model.get("ready"))
    if probability_ready:
        message = "Preferencia humana validada y lista para puntuar."
    elif ready:
        message = (
            "Afinidad historica lista para ordenar; preferencia humana en calentamiento "
            f"({accepted}/{MIN_EXAMPLES_PER_CLASS} aceptadas, "
            f"{rejected}/{MIN_EXAMPLES_PER_CLASS} rechazadas)."
        )
    else:
        message = "Faltan historicos utilizables o decisiones humanas suficientes."
    return {
        "ready": ready,
        "version": model["version"],
        "schema_version": model["schema_version"],
        "trained_at": model.get("trained_at"),
        "score_kind": model.get("score_kind", "unavailable"),
        "probability_ready": probability_ready,
        "historic_examples": historic,
        "examples": accepted + rejected,
        "accepted_examples": accepted,
        "rejected_examples": rejected,
        "vocabulary_size": len(model.get("vocabulary") or []),
        "domain_vocabulary_size": len((model.get("domain_model") or {}).get("vocabulary") or []),
        "reliability": model.get("reliability") or _empty_reliability(),
        "validation": model.get("validation") or _empty_validation(),
        "fingerprint": model.get("fingerprint"),
        "review_progress": _review_progress(accepted, rejected),
        "message": message,
    }


def build_learning_model(
    examples: list[dict[str, Any]],
    historic_examples: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    historic_examples = _deduplicate_historic_examples(historic_examples or [])
    preference = _build_preference_state(examples)
    validation = _validate_preference(examples)
    accepted = int(preference["labels"]["accepted"]["examples"])
    rejected = int(preference["labels"]["rejected"]["examples"])
    preference_ready = accepted >= MIN_EXAMPLES_PER_CLASS and rejected >= MIN_EXAMPLES_PER_CLASS
    probability_ready = bool(
        preference_ready
        and validation.get("available")
        and validation.get("calibrated")
        and float(validation.get("balanced_accuracy") or 0) >= 0.55
    )
    reliability = _learning_reliability(accepted, rejected, validation, probability_ready)
    domain_model = _build_domain_model(historic_examples)
    ready = bool(domain_model.get("ready") or probability_ready)
    score_kind = "calibrated_preference" if probability_ready else "ranking_affinity" if domain_model.get("ready") else "unavailable"

    return {
        "schema_version": MODEL_SCHEMA_VERSION,
        "version": MODEL_VERSION,
        "algorithm": MODEL_ALGORITHM,
        "ready": ready,
        "score_kind": score_kind,
        "probability_ready": probability_ready,
        "trained_at": datetime.now(timezone.utc).isoformat(),
        "min_examples_per_class": MIN_EXAMPLES_PER_CLASS,
        "alpha": ALPHA,
        "vocabulary": preference["vocabulary"],
        "labels": preference["labels"],
        "human_prior": preference["human_prior"],
        "observed_human_prior": preference["observed_human_prior"],
        "preference_model": {
            "algorithm": "multinomial_naive_bayes",
            "ready": preference_ready,
            "uses_historic_prior": False,
            "features": ["title", "description", "body_text"],
        },
        "historic_examples": int(domain_model.get("examples") or 0),
        "domain_model": domain_model,
        "reliability": reliability,
        "validation": validation,
        "fingerprint": _dataset_fingerprint(examples, historic_examples),
    }


def score_article(conn: sqlite3.Connection, article: ExtractedArticle, classification: dict[str, Any]) -> dict[str, Any]:
    del classification  # Generated extraction fields must not leak into relevance scoring.
    model = load_learning_model(conn)
    if not model or not model.get("ready"):
        return _unavailable_prediction("El modelo local aun no tiene historicos o decisiones suficientes.")
    example = {
        "title": article.title,
        "description": article.description,
        "body_text": article.body_text,
    }
    return predict_with_model(model, example)


def apply_learning_score(conn: sqlite3.Connection, article: ExtractedArticle, classification: dict[str, Any]) -> dict[str, Any]:
    # Extraction confidence answers "how reliable are the extracted fields?";
    # the local score answers "how useful is this item for the active review corpus?". They are
    # deliberately kept independent.
    classification["learning"] = score_article(conn, article, classification)
    return classification


def predict_with_model(model: dict[str, Any], example: dict[str, Any]) -> dict[str, Any]:
    if not _is_valid_model(model) or not model.get("ready"):
        return _unavailable_prediction("Modelo local v2 no entrenado o incompatible.")

    domain_prediction = _predict_domain(model["domain_model"], example)
    accepted = int(model["labels"]["accepted"]["examples"])
    rejected = int(model["labels"]["rejected"]["examples"])

    if model.get("probability_ready"):
        preference = _predict_preference(model, example)
        calibrated = _apply_calibration(float(preference["raw_score"]), model["validation"].get("calibration") or {})
        reliability = float((model.get("reliability") or {}).get("score") or 0)
        score = 0.5 + reliability * (calibrated - 0.5)
        score = max(0.05, min(0.95, score))
        label = "probable_aceptada" if score >= 0.62 else "probable_rechazada" if score <= 0.38 else "revision"
        top_tokens = ", ".join(item["token"] for item in preference["evidence"][:4]) or "sin senales dominantes"
        reason = (
            f"Preferencia humana validada: {round(score * 100)}%; "
            f"senales: {top_tokens}. Afinidad historica: {round(domain_prediction['score'] * 100)}%."
        )
        evidence = preference["evidence"]
        coverage = preference["coverage"]
        score_kind = "calibrated_preference"
    else:
        score = float(domain_prediction["score"])
        label = "revision"
        evidence = domain_prediction["evidence"]
        coverage = domain_prediction["coverage"]
        score_kind = "ranking_affinity"
        reason = (
            f"Afinidad historica para ordenar: {round(score * 100)}%. "
            f"Preferencia humana en calentamiento ({accepted}/{MIN_EXAMPLES_PER_CLASS} aceptadas, "
            f"{rejected}/{MIN_EXAMPLES_PER_CLASS} rechazadas); requiere revision humana."
        )

    return {
        "ready": True,
        "score": round(score, 4),
        "score_kind": score_kind,
        "label": label,
        "reason": reason,
        "evidence": evidence[:8],
        "coverage": round(float(coverage), 4),
        "probability_ready": bool(model.get("probability_ready")),
        "reliability": model.get("reliability") or _empty_reliability(),
        "validation": model.get("validation") or _empty_validation(),
        "domain_affinity": round(float(domain_prediction["score"]), 4),
        "model_version": model["version"],
        "schema_version": model["schema_version"],
        "trained_at": model.get("trained_at"),
        "fingerprint": model.get("fingerprint"),
    }


def score_pending_articles(conn: sqlite3.Connection) -> int:
    model = load_learning_model(conn)
    if not model or not model.get("ready"):
        return 0
    rows = conn.execute(
        """
        SELECT id, title, description, body_text
        FROM articles
        WHERE status = 'pending'
        ORDER BY id DESC
        """
    ).fetchall()
    updated = 0
    for row in rows:
        prediction = predict_with_model(model, _sqlite_row_to_dict(row))
        if prediction.get("score") is None:
            continue
        conn.execute(
            """
            UPDATE articles
            SET learning_score = ?, learning_label = ?, learning_reason = ?,
                learning_model_version = ?, learning_reliability = ?,
                learning_scored_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (
                prediction["score"],
                prediction["label"],
                prediction["reason"],
                prediction.get("model_version"),
                float((prediction.get("reliability") or {}).get("score") or 0),
                row["id"],
            ),
        )
        updated += 1
    return updated


def token_counts(example: dict[str, Any]) -> Counter[str]:
    """Compatibility helper: raw, field-aware features for human preference."""
    return _preference_token_counts(example)


def _preference_token_counts(example: dict[str, Any]) -> Counter[str]:
    tokens: Counter[str] = Counter()
    for field, weight in (("title", 3), ("description", 2), ("body_text", 1)):
        field_tokens = _tokenize(str(example.get(field) or ""))
        for token in field_tokens:
            tokens[f"term:{token}"] += weight
            tokens[f"{field}:{token}"] += weight
        for left, right in zip(field_tokens, field_tokens[1:]):
            tokens[f"{field}:bigram:{left}_{right}"] += max(1, weight - 1)
    return tokens


def _domain_token_counts(example: dict[str, Any], *, include_curated_keywords: bool) -> Counter[str]:
    tokens: Counter[str] = Counter()
    for field, weight in (("title", 3), ("description", 1)):
        field_tokens = _tokenize(str(example.get(field) or ""))
        for token in field_tokens:
            tokens[f"term:{token}"] += weight
            tokens[f"{field}:{token}"] += weight
        for left, right in zip(field_tokens, field_tokens[1:]):
            tokens[f"{field}:bigram:{left}_{right}"] += max(1, weight - 1)

    if include_curated_keywords:
        for keyword in split_keywords(example.get("keywords")):
            keyword_tokens = _tokenize(keyword)
            for token in keyword_tokens:
                # Curated keywords enrich the shared domain vocabulary. We do
                # not create keyword-only features because incoming articles
                # intentionally avoid classifier-generated fields.
                tokens[f"term:{token}"] += 3
    return tokens


def _build_preference_state(examples: list[dict[str, Any]]) -> dict[str, Any]:
    counters = {"accepted": Counter(), "rejected": Counter()}
    example_counts = {"accepted": 0, "rejected": 0}
    for example in examples:
        label = example.get("label")
        if label not in counters:
            continue
        counts = _preference_token_counts(example)
        if not counts:
            continue
        counters[label].update(counts)
        example_counts[label] += 1

    combined = counters["accepted"] + counters["rejected"]
    ranked = sorted(combined, key=lambda token: (-combined[token], token))[:MAX_PREFERENCE_FEATURES]
    vocabulary = sorted(ranked)
    selected = set(vocabulary)
    labels: dict[str, Any] = {}
    for label in ("accepted", "rejected"):
        filtered = {token: int(counters[label][token]) for token in vocabulary if counters[label][token] > 0}
        labels[label] = {
            "examples": example_counts[label],
            "token_total": sum(filtered.values()),
            "tokens": filtered,
        }

    total = example_counts["accepted"] + example_counts["rejected"]
    # Queue relevance should be learned from evidence, not from whichever
    # review button happened to be used more often. Keep the model prior
    # balanced and expose the observed prior separately for audit.
    human_prior = {"accepted": 0.5, "rejected": 0.5}
    observed_human_prior = {
        label: round(example_counts[label] / total, 8)
        for label in ("accepted", "rejected")
    } if total else {"accepted": 0.5, "rejected": 0.5}
    return {
        "alpha": ALPHA,
        "vocabulary": vocabulary,
        "vocabulary_set": selected,
        "labels": labels,
        "human_prior": human_prior,
        "observed_human_prior": observed_human_prior,
    }


def _build_domain_model(historic_examples: list[dict[str, Any]]) -> dict[str, Any]:
    documents = [
        counts
        for example in historic_examples
        if (counts := _domain_token_counts(example, include_curated_keywords=True))
    ]
    document_count = len(documents)
    empty = {
        "algorithm": "tfidf_centroid_cosine",
        "ready": False,
        "examples": document_count,
        "features": ["title", "description", "curated_keywords"],
        "vocabulary": [],
        "idf": {},
        "centroid": {},
        "reference": {"p90_similarity": 0.0},
    }
    if document_count < MIN_HISTORIC_EXAMPLES:
        return empty

    document_frequency: Counter[str] = Counter()
    total_frequency: Counter[str] = Counter()
    for counts in documents:
        document_frequency.update(counts.keys())
        total_frequency.update(counts)
    minimum_df = 2 if document_count >= 20 else 1
    candidates = [token for token, df in document_frequency.items() if df >= minimum_df]
    idf_all = {
        token: math.log((1 + document_count) / (1 + document_frequency[token])) + 1.0
        for token in candidates
    }
    ranked = sorted(
        candidates,
        key=lambda token: (-(total_frequency[token] * idf_all[token]), token),
    )[:MAX_DOMAIN_FEATURES]
    vocabulary = sorted(ranked)
    if not vocabulary:
        return empty
    selected = set(vocabulary)
    idf = {token: round(idf_all[token], 8) for token in vocabulary}

    centroid_accumulator: Counter[str] = Counter()
    for counts in documents:
        vector = _tfidf_vector(counts, selected, idf)
        norm = _vector_norm(vector)
        if norm:
            for token, value in vector.items():
                centroid_accumulator[token] += value / norm
    centroid_norm = _vector_norm(centroid_accumulator)
    if not centroid_norm:
        return empty
    centroid = {
        token: round(value / centroid_norm, 8)
        for token, value in centroid_accumulator.items()
        if value
    }
    similarities = []
    for counts in documents:
        vector = _tfidf_vector(counts, selected, idf)
        similarities.append(_cosine(vector, centroid))
    scale = max(_percentile(similarities, 0.9), 1e-9)
    return {
        "algorithm": "tfidf_centroid_cosine",
        "ready": True,
        "examples": document_count,
        "features": ["title", "description", "curated_keywords"],
        "vocabulary": vocabulary,
        "idf": idf,
        "centroid": centroid,
        "reference": {
            "p10_similarity": round(_percentile(similarities, 0.1), 8),
            "p50_similarity": round(_percentile(similarities, 0.5), 8),
            "p90_similarity": round(scale, 8),
        },
    }


def _predict_domain(domain_model: dict[str, Any], example: dict[str, Any]) -> dict[str, Any]:
    if not domain_model.get("ready"):
        return {"score": 0.5, "similarity": 0.0, "coverage": 0.0, "evidence": []}
    vocabulary = set(domain_model.get("vocabulary") or [])
    counts = _domain_token_counts(example, include_curated_keywords=False)
    known_weight = sum(count for token, count in counts.items() if token in vocabulary)
    total_weight = sum(counts.values())
    coverage = known_weight / total_weight if total_weight else 0.0
    vector = _tfidf_vector(counts, vocabulary, domain_model.get("idf") or {})
    centroid = domain_model.get("centroid") or {}
    similarity = _cosine(vector, centroid)
    scale = float((domain_model.get("reference") or {}).get("p90_similarity") or 0)
    normalized = min(1.0, similarity / scale) if scale > 0 else 0.0
    # Positive-only history can establish affinity, not rejection. No match is
    # therefore neutral (0.5), while strong affinity tops out at 0.9.
    score = 0.5 + 0.4 * normalized

    norm = _vector_norm(vector)
    evidence = []
    if norm:
        for token, value in vector.items():
            contribution = (value / norm) * float(centroid.get(token, 0))
            if contribution > 0:
                evidence.append({"token": _display_token(token), "weight": round(contribution, 4)})
    evidence.sort(key=lambda item: (-float(item["weight"]), item["token"]))
    return {
        "score": round(score, 6),
        "similarity": round(similarity, 8),
        "coverage": round(coverage, 6),
        "evidence": evidence[:8],
    }


def _predict_preference(model: dict[str, Any], example: dict[str, Any]) -> dict[str, Any]:
    vocabulary = set(model.get("vocabulary") or [])
    counts = _preference_token_counts(example)
    known_counts = {token: count for token, count in counts.items() if token in vocabulary}
    total_weight = sum(counts.values())
    known_weight = sum(known_counts.values())
    coverage = known_weight / total_weight if total_weight else 0.0
    labels = model["labels"]
    alpha = float(model.get("alpha") or 1.0)
    vocab_size = max(len(vocabulary), 1)
    log_scores: dict[str, float] = {}
    for label in ("accepted", "rejected"):
        payload = labels[label]
        token_payload = payload["tokens"]
        token_total = float(payload["token_total"])
        # Counts remain in the artifact for audit, while inference uses the
        # explicitly serialized balanced prior below.
        prior = float((model.get("human_prior") or {}).get(label, 0.5))
        log_score = math.log(max(prior, 1e-12))
        denominator = token_total + alpha * vocab_size
        for token, count in known_counts.items():
            probability = (float(token_payload.get(token, 0)) + alpha) / denominator
            log_score += min(count, 3) * math.log(probability)
        log_scores[label] = log_score

    max_log = max(log_scores.values())
    accepted_exp = math.exp(log_scores["accepted"] - max_log)
    rejected_exp = math.exp(log_scores["rejected"] - max_log)
    raw_score = accepted_exp / (accepted_exp + rejected_exp)

    accepted_payload = labels["accepted"]
    rejected_payload = labels["rejected"]
    accepted_denominator = float(accepted_payload["token_total"]) + alpha * vocab_size
    rejected_denominator = float(rejected_payload["token_total"]) + alpha * vocab_size
    evidence = []
    for token, count in known_counts.items():
        accepted_probability = (float(accepted_payload["tokens"].get(token, 0)) + alpha) / accepted_denominator
        rejected_probability = (float(rejected_payload["tokens"].get(token, 0)) + alpha) / rejected_denominator
        contribution = min(count, 3) * math.log(accepted_probability / rejected_probability)
        if abs(contribution) >= 0.08:
            evidence.append({"token": _display_token(token), "weight": round(contribution, 3)})
    evidence.sort(key=lambda item: (-abs(float(item["weight"])), item["token"]))
    return {
        "raw_score": raw_score,
        "coverage": coverage,
        "evidence": evidence[:8],
    }


def _validate_preference(examples: list[dict[str, Any]]) -> dict[str, Any]:
    grouped = {
        label: [
            example
            for example in examples
            if example.get("label") == label and _preference_token_counts(example)
        ]
        for label in ("accepted", "rejected")
    }
    minimum = min(len(grouped["accepted"]), len(grouped["rejected"]))
    if minimum < MIN_EXAMPLES_PER_CLASS:
        return _empty_validation(
            f"Se requieren {MIN_EXAMPLES_PER_CLASS} ejemplos por clase para validacion fuera de muestra."
        )

    folds = min(5, minimum)
    outcomes: list[int] = []
    scores: list[float] = []
    for fold in range(folds):
        training: list[dict[str, Any]] = []
        held_out: list[dict[str, Any]] = []
        for label in ("accepted", "rejected"):
            for index, example in enumerate(grouped[label]):
                (held_out if index % folds == fold else training).append(example)
        state = _build_preference_state(training)
        validation_model = {
            "vocabulary": state["vocabulary"],
            "labels": state["labels"],
            "alpha": ALPHA,
            "human_prior": state["human_prior"],
        }
        for example in held_out:
            scores.append(float(_predict_preference(validation_model, example)["raw_score"]))
            outcomes.append(1 if example["label"] == "accepted" else 0)

    positives = sum(outcomes)
    negatives = len(outcomes) - positives
    true_positive_rate = sum(score >= 0.5 and outcome == 1 for score, outcome in zip(scores, outcomes)) / positives
    true_negative_rate = sum(score < 0.5 and outcome == 0 for score, outcome in zip(scores, outcomes)) / negatives
    balanced_accuracy = (true_positive_rate + true_negative_rate) / 2
    brier = sum((score - outcome) ** 2 for score, outcome in zip(scores, outcomes)) / len(outcomes)
    slope, intercept = _fit_platt(scores, outcomes)
    calibrated_scores = [_sigmoid(slope * _logit(score) + intercept) for score in scores]
    calibrated_brier = sum((score - outcome) ** 2 for score, outcome in zip(calibrated_scores, outcomes)) / len(outcomes)
    return {
        "available": True,
        "calibrated": True,
        "method": "stratified_oof",
        "folds": folds,
        "examples": len(outcomes),
        "balanced_accuracy": round(balanced_accuracy, 4),
        "brier_score": round(brier, 4),
        "calibrated_brier_score": round(calibrated_brier, 4),
        "calibration": {
            "method": "platt_oof",
            "slope": round(slope, 8),
            "intercept": round(intercept, 8),
        },
        "message": "Metricas calculadas fuera de muestra; no son metricas de entrenamiento.",
    }


def _fit_platt(scores: list[float], outcomes: list[int]) -> tuple[float, float]:
    logits = [_logit(score) for score in scores]
    positives = sum(outcomes)
    negatives = len(outcomes) - positives
    minimum = min(positives, negatives)
    positive_target = (minimum + 1) / (minimum + 2)
    negative_target = 1 / (minimum + 2)
    targets = [positive_target if outcome else negative_target for outcome in outcomes]
    # Equal total weight per class keeps an imbalanced review history from
    # silently reintroducing a class-frequency prior during calibration.
    weights = [0.5 / positives if outcome else 0.5 / negatives for outcome in outcomes]
    slope = 1.0
    intercept = 0.0
    for _ in range(300):
        predictions = [_sigmoid(slope * value + intercept) for value in logits]
        gradient_slope = sum(
            weight * (prediction - target) * value
            for prediction, target, value, weight in zip(predictions, targets, logits, weights)
        )
        gradient_intercept = sum(
            weight * (prediction - target)
            for prediction, target, weight in zip(predictions, targets, weights)
        )
        gradient_slope += 0.01 * slope
        slope = max(-8.0, min(8.0, slope - 0.05 * gradient_slope))
        intercept = max(-8.0, min(8.0, intercept - 0.05 * gradient_intercept))
    return slope, intercept


def _apply_calibration(score: float, calibration: dict[str, Any]) -> float:
    if calibration.get("method") != "platt_oof":
        return score
    slope = float(calibration.get("slope") or 0)
    intercept = float(calibration.get("intercept") or 0)
    return _sigmoid(slope * _logit(score) + intercept)


def _learning_reliability(
    accepted: int,
    rejected: int,
    validation: dict[str, Any],
    probability_ready: bool,
) -> dict[str, Any]:
    minimum = min(accepted, rejected)
    if not probability_ready:
        score = min(0.1, minimum / max(MIN_EXAMPLES_PER_CLASS, 1) * 0.1)
        return {
            "level": "insufficient" if minimum < MIN_EXAMPLES_PER_CLASS else "low",
            "score": round(score, 3),
            "min_class_examples": minimum,
            "message": "La afinidad puede ordenar, pero aun no hay probabilidad humana confiable.",
        }
    support = min(1.0, minimum / 20)
    skill = max(0.0, min(1.0, (float(validation.get("balanced_accuracy") or 0.5) - 0.5) * 2))
    score = support * skill
    level = "high" if score >= 0.7 else "medium" if score >= 0.35 else "low"
    return {
        "level": level,
        "score": round(score, 3),
        "min_class_examples": minimum,
        "message": "Confiabilidad basada en soporte por clase y validacion fuera de muestra.",
    }


def _empty_reliability() -> dict[str, Any]:
    return {
        "level": "insufficient",
        "score": 0.0,
        "min_class_examples": 0,
        "message": "Sin evidencia humana suficiente.",
    }


def _empty_validation(message: str = "Validacion no disponible.") -> dict[str, Any]:
    return {
        "available": False,
        "calibrated": False,
        "method": None,
        "examples": 0,
        "balanced_accuracy": None,
        "brier_score": None,
        "calibration": None,
        "message": message,
    }


def _review_progress(accepted: int, rejected: int) -> dict[str, int]:
    return {
        "accepted": accepted,
        "rejected": rejected,
        "required_per_class": MIN_EXAMPLES_PER_CLASS,
        "accepted_remaining": max(0, MIN_EXAMPLES_PER_CLASS - accepted),
        "rejected_remaining": max(0, MIN_EXAMPLES_PER_CLASS - rejected),
    }


def _unavailable_prediction(reason: str) -> dict[str, Any]:
    return {
        "ready": False,
        "score": None,
        "score_kind": "unavailable",
        "label": "sin_modelo",
        "reason": reason,
        "evidence": [],
        "coverage": 0.0,
        "probability_ready": False,
    }


def _is_valid_model(model: Any) -> bool:
    if not isinstance(model, dict):
        return False
    if model.get("schema_version") != MODEL_SCHEMA_VERSION or model.get("version") != MODEL_VERSION:
        return False
    if model.get("algorithm") != MODEL_ALGORITHM:
        return False
    try:
        alpha = float(model["alpha"])
        vocabulary = model["vocabulary"]
        labels = model["labels"]
        domain = model["domain_model"]
        validation = model["validation"]
        reliability = model["reliability"]
        human_prior = model["human_prior"]
    except (KeyError, TypeError, ValueError):
        return False
    if not math.isfinite(alpha) or alpha <= 0:
        return False
    if not isinstance(human_prior, dict):
        return False
    try:
        accepted_prior = float(human_prior["accepted"])
        rejected_prior = float(human_prior["rejected"])
    except (KeyError, TypeError, ValueError):
        return False
    if (
        not math.isfinite(accepted_prior)
        or not math.isfinite(rejected_prior)
        or accepted_prior <= 0
        or rejected_prior <= 0
        or not math.isclose(accepted_prior + rejected_prior, 1.0, abs_tol=1e-9)
    ):
        return False
    if not isinstance(vocabulary, list) or len(vocabulary) != len(set(vocabulary)) or not all(isinstance(item, str) for item in vocabulary):
        return False
    vocabulary_set = set(vocabulary)
    if not isinstance(labels, dict):
        return False
    for label in ("accepted", "rejected"):
        payload = labels.get(label)
        if not isinstance(payload, dict) or not isinstance(payload.get("tokens"), dict):
            return False
        try:
            examples = int(payload["examples"])
            token_total = float(payload["token_total"])
            stored_total = sum(float(value) for value in payload["tokens"].values())
        except (KeyError, TypeError, ValueError):
            return False
        if examples < 0 or token_total < 0 or not math.isclose(token_total, stored_total, abs_tol=1e-9):
            return False
        if not set(payload["tokens"]).issubset(vocabulary_set):
            return False
    if not isinstance(domain, dict) or not isinstance(validation, dict) or not isinstance(reliability, dict):
        return False
    domain_vocabulary = domain.get("vocabulary")
    if not isinstance(domain_vocabulary, list) or not isinstance(domain.get("idf"), dict) or not isinstance(domain.get("centroid"), dict):
        return False
    if domain.get("ready"):
        domain_set = set(domain_vocabulary)
        if not domain_set or not set(domain["idf"]).issubset(domain_set) or not set(domain["centroid"]).issubset(domain_set):
            return False
    return True


def _tfidf_vector(counts: Counter[str], vocabulary: set[str], idf: dict[str, Any]) -> dict[str, float]:
    return {
        token: (1.0 + math.log(float(count))) * float(idf[token])
        for token, count in counts.items()
        if token in vocabulary and count > 0 and token in idf
    }


def _vector_norm(vector: dict[str, float] | Counter[str]) -> float:
    return math.sqrt(sum(float(value) ** 2 for value in vector.values()))


def _cosine(left: dict[str, float], right: dict[str, Any]) -> float:
    left_norm = _vector_norm(left)
    right_norm = _vector_norm(right)
    if not left_norm or not right_norm:
        return 0.0
    dot = sum(value * float(right.get(token, 0)) for token, value in left.items())
    return max(0.0, min(1.0, dot / (left_norm * right_norm)))


def _percentile(values: list[float], fraction: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    position = max(0.0, min(1.0, fraction)) * (len(ordered) - 1)
    lower = int(math.floor(position))
    upper = int(math.ceil(position))
    if lower == upper:
        return ordered[lower]
    weight = position - lower
    return ordered[lower] * (1 - weight) + ordered[upper] * weight


def _dataset_fingerprint(
    examples: list[dict[str, Any]],
    historic_examples: list[dict[str, Any]],
) -> str:
    digest = hashlib.sha256(
        (
            f"{MODEL_VERSION}|{ALPHA}|{MIN_EXAMPLES_PER_CLASS}|{MIN_HISTORIC_EXAMPLES}|"
            f"{MAX_PREFERENCE_FEATURES}|{MAX_DOMAIN_FEATURES}"
        ).encode()
    )
    groups = (
        ("human", examples, ("label", "title", "description", "body_text")),
        ("historic", historic_examples, ("title", "description", "keywords")),
    )
    for name, rows, fields in groups:
        records = sorted(
            "\x1f".join(normalize_text(str(row.get(field) or "")) for field in fields)
            for row in rows
        )
        digest.update(name.encode())
        for record in records:
            digest.update(record.encode("utf-8"))
            digest.update(b"\x00")
    return digest.hexdigest()


def _deduplicate_historic_examples(examples: list[dict[str, Any]]) -> list[dict[str, Any]]:
    unique: list[dict[str, Any]] = []
    seen: set[str] = set()
    for example in examples:
        title = normalize_text(str(example.get("title") or ""))
        description = normalize_text(str(example.get("description") or ""))
        keywords = normalize_text(str(example.get("keywords") or ""))
        key = title or f"{description}\x1f{keywords}"
        if not key or key in seen:
            continue
        seen.add(key)
        unique.append(example)
    return unique


def _display_token(token: str) -> str:
    return token.rsplit(":", 1)[-1].replace("_", " ")


def _logit(score: float) -> float:
    clipped = max(1e-6, min(1 - 1e-6, score))
    return math.log(clipped / (1 - clipped))


def _sigmoid(value: float) -> float:
    if value >= 0:
        exponent = math.exp(-value)
        return 1 / (1 + exponent)
    exponent = math.exp(value)
    return exponent / (1 + exponent)


def _tokenize(text: str) -> list[str]:
    normalized = normalize_text(text)
    raw_tokens: list[str] = []
    current: list[str] = []
    for char in normalized:
        if char.isalnum():
            current.append(char)
        elif current:
            raw_tokens.append("".join(current))
            current = []
    if current:
        raw_tokens.append("".join(current))
    return [
        token
        for token in raw_tokens
        if len(token) >= 3 and token not in STOPWORDS and not token.isdigit()
    ][:4000]


def _row_to_example(row: sqlite3.Row) -> dict[str, Any]:
    data = _sqlite_row_to_dict(row)
    data["label"] = data.pop("status")
    return data


def _sqlite_row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {key: row[key] for key in row.keys()}
