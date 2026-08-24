from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.db import get_conn, init_db, json_dumps
from app.local_learning import (
    MAX_PREFERENCE_FEATURES,
    MODEL_META_KEY,
    MODEL_SCHEMA_VERSION,
    MODEL_VERSION,
    apply_learning_score,
    build_learning_model,
    load_learning_model,
    model_summary,
    predict_with_model,
    score_pending_articles,
    train_learning_model,
)
from app.scraper import ExtractedArticle


def _human_examples(accepted: int = 10, rejected: int = 10) -> list[dict[str, str]]:
    examples = []
    for index in range(accepted):
        examples.append(
            {
                "label": "accepted",
                "title": f"Empresa instala paneles solares en proyecto numero {index}",
                "description": "Ampliacion de energia renovable en zona industrial",
                "body_text": "Investigacion sobre transicion energetica y baterias",
            }
        )
    for index in range(rejected):
        examples.append(
            {
                "label": "rejected",
                "title": f"Festival de musica anuncia artistas numero {index}",
                "description": "Agenda cultural con conciertos y entradas",
                "body_text": "Espectaculo musical para el fin de semana",
            }
        )
    return examples


def _historic_examples(count: int = 12) -> list[dict[str, str]]:
    return [
        {
            "title": f"Instalan paneles solares durante proyecto energetico numero {index}",
            "description": "La empresa amplio la generacion renovable con baterias",
            "keywords": "paneles solares, baterias, energia renovable",
        }
        for index in range(count)
    ]


def _article(body_text: str = "Proyecto de energia renovable") -> ExtractedArticle:
    return ExtractedArticle(
        url="https://example.com/noticia",
        canonical_url="https://example.com/noticia",
        title="Empresa instala paneles solares",
        description="Ampliacion de baterias en zona industrial",
        body_text=body_text,
        published="2026-07-15",
        media="Agencia Energia",
    )


def test_validated_preference_model_separates_accepted_and_rejected_examples():
    model = build_learning_model(_human_examples())

    accepted_prediction = predict_with_model(
        model,
        {
            "title": "Empresa instala baterias y paneles solares",
            "description": "Nueva ampliacion de energia renovable",
            "body_text": "Investigacion sobre transicion energetica",
        },
    )
    rejected_prediction = predict_with_model(
        model,
        {
            "title": "Agenda de festival musical",
            "description": "Artistas y conciertos para el fin de semana",
            "body_text": "Venta de entradas para el espectaculo",
        },
    )

    assert model["schema_version"] == MODEL_SCHEMA_VERSION
    assert model["ready"] is True
    assert model["probability_ready"] is True
    assert model["validation"]["available"] is True
    assert model["validation"]["calibrated"] is True
    assert accepted_prediction["score"] > 0.62
    assert accepted_prediction["label"] == "probable_aceptada"
    assert rejected_prediction["score"] < 0.38
    assert rejected_prediction["label"] == "probable_rechazada"


def test_oov_tokens_are_ignored_by_preference_inference():
    model = build_learning_model(_human_examples())
    base = {
        "title": "Empresa instala paneles solares",
        "description": "Ampliacion de energia renovable",
        "body_text": "Investigacion sobre transicion energetica",
    }
    with_oov = {
        **base,
        "body_text": base["body_text"] + " " + " ".join(f"palabrainexistente{_letters(index)}" for index in range(200)),
    }

    base_prediction = predict_with_model(model, base)
    oov_prediction = predict_with_model(model, with_oov)

    assert oov_prediction["score"] == base_prediction["score"]
    assert oov_prediction["label"] == base_prediction["label"]


def test_only_oov_tokens_keep_the_balanced_prior():
    model = build_learning_model(_human_examples())

    empty_prediction = predict_with_model(model, {"title": "", "description": "", "body_text": ""})
    oov_prediction = predict_with_model(
        model,
        {"title": " ".join(f"terminodesconocido{_letters(index)}" for index in range(50))},
    )

    assert empty_prediction["score"] == pytest.approx(0.5)
    assert oov_prediction["score"] == empty_prediction["score"]
    assert oov_prediction["evidence"] == []


def test_calibration_keeps_oov_neutral_with_imbalanced_human_classes():
    model = build_learning_model(_human_examples(accepted=5, rejected=20))

    prediction = predict_with_model(
        model,
        {"title": " ".join(f"terminodesconocido{_letters(index)}" for index in range(50))},
    )

    assert model["probability_ready"] is True
    assert prediction["score"] == pytest.approx(0.5, abs=1e-4)
    assert prediction["label"] == "revision"


def test_preference_inference_reads_alpha_from_the_serialized_model():
    model = build_learning_model(_human_examples())
    low_alpha = deepcopy(model)
    high_alpha = deepcopy(model)
    low_alpha["alpha"] = 0.05
    high_alpha["alpha"] = 100.0
    ambiguous = {
        "title": "Empresa festival paneles musica",
        "description": "Energia y agenda cultural",
        "body_text": "Transicion energetica y conciertos",
    }

    low_prediction = predict_with_model(low_alpha, ambiguous)
    high_prediction = predict_with_model(high_alpha, ambiguous)

    assert low_prediction["score"] != high_prediction["score"]
    assert abs(high_prediction["score"] - 0.5) < abs(low_prediction["score"] - 0.5)


def test_cold_start_uses_historic_affinity_without_claiming_probability():
    model = build_learning_model(_human_examples(accepted=1, rejected=4), _historic_examples())
    prediction = predict_with_model(
        model,
        {
            "title": "Empresa instala paneles solares",
            "description": "Ampliacion de energia renovable en zona industrial",
            "body_text": "Texto nuevo que no existe en el Excel historico",
        },
    )

    assert model["ready"] is True
    assert model["probability_ready"] is False
    assert model["score_kind"] == "ranking_affinity"
    assert model["reliability"]["level"] == "insufficient"
    assert prediction["score_kind"] == "ranking_affinity"
    assert prediction["label"] == "revision"
    assert 0.5 <= prediction["score"] <= 0.9
    assert "requiere revision humana" in prediction["reason"]


def test_unseen_body_does_not_change_historic_domain_affinity():
    model = build_learning_model(_human_examples(accepted=1, rejected=4), _historic_examples())
    base = {
        "title": "Empresa instala paneles solares",
        "description": "Ampliacion de baterias en zona industrial",
        "body_text": "",
    }
    long_oov_body = {
        **base,
        "body_text": " ".join(f"cuerpodesconocido{_letters(index)}" for index in range(1000)),
    }

    assert predict_with_model(model, base)["score"] == predict_with_model(model, long_oov_body)["score"]


def test_historic_examples_do_not_change_the_balanced_human_prior():
    humans = _human_examples(accepted=1, rejected=4)
    small_history = build_learning_model(humans, _historic_examples(3))
    large_history = build_learning_model(humans, _historic_examples(100))

    assert small_history["human_prior"] == {"accepted": 0.5, "rejected": 0.5}
    assert large_history["human_prior"] == small_history["human_prior"]
    assert large_history["observed_human_prior"] == small_history["observed_human_prior"]
    assert large_history["labels"]["accepted"]["examples"] == 1
    assert large_history["labels"]["rejected"]["examples"] == 4


def test_domain_vocabulary_contains_only_features_available_at_inference():
    history = _historic_examples(4)
    history.append(dict(history[0]))
    model = build_learning_model([], history)

    assert model["historic_examples"] == 4
    assert model["domain_model"]["ready"] is True
    assert not any(token.startswith("keyword:") for token in model["domain_model"]["vocabulary"])


def test_preference_vocabulary_and_token_totals_are_consistent_after_pruning():
    accepted_words = " ".join(f"aceptada{_letters(index)}" for index in range(2500))
    rejected_words = " ".join(f"rechazada{_letters(index)}" for index in range(2500))
    model = build_learning_model(
        [
            {"label": "accepted", "title": accepted_words},
            {"label": "rejected", "title": rejected_words},
        ]
    )
    vocabulary = set(model["vocabulary"])

    assert len(vocabulary) == MAX_PREFERENCE_FEATURES
    for label in ("accepted", "rejected"):
        payload = model["labels"][label]
        assert set(payload["tokens"]).issubset(vocabulary)
        assert payload["token_total"] == sum(payload["tokens"].values())


def test_apply_learning_score_keeps_extraction_confidence_unchanged(tmp_path):
    db_path = tmp_path / "learning.sqlite3"
    init_db(db_path)
    with get_conn(db_path) as conn:
        conn.executemany(
            "INSERT INTO articles(title, description, keywords, status, confidence, imported_from_excel) VALUES (?, ?, ?, 'historic', 1, 1)",
            [(row["title"], row["description"], row["keywords"]) for row in _historic_examples(4)],
        )
        train_learning_model(conn)
        classification = {
            "article": {"keywords": "paneles solares"},
            "confidence": 0.87,
            "reason": "Extraccion local",
            "extraction_reason": "Extraccion local",
        }

        result = apply_learning_score(conn, _article(), classification)

    assert result["confidence"] == 0.87
    assert result["extraction_reason"] == "Extraccion local"
    assert result["learning"]["score_kind"] == "ranking_affinity"


@pytest.mark.parametrize(
    "payload",
    [
        {"version": "arana-web-local-learning-v1", "ready": True},
        {"schema_version": MODEL_SCHEMA_VERSION, "version": MODEL_VERSION},
        "not-a-model",
    ],
)
def test_old_or_malformed_models_are_invalidated(tmp_path, payload):
    db_path = tmp_path / "learning.sqlite3"
    init_db(db_path)
    with get_conn(db_path) as conn:
        conn.execute("INSERT INTO meta(key, value) VALUES (?, ?)", (MODEL_META_KEY, json_dumps(payload)))

        assert load_learning_model(conn) is None


def test_prediction_rejects_an_old_model_version():
    model = build_learning_model(_human_examples())
    stale = deepcopy(model)
    stale["version"] = "arana-web-local-learning-v1"

    prediction = predict_with_model(stale, {"title": "Empresa instala paneles solares"})

    assert prediction["ready"] is False
    assert prediction["score"] is None


def test_training_persists_current_model_and_scores_cold_start_pending_article(tmp_path):
    db_path = tmp_path / "learning.sqlite3"
    init_db(db_path)
    with get_conn(db_path) as conn:
        conn.executemany(
            "INSERT INTO articles(title, description, keywords, status, confidence, imported_from_excel) VALUES (?, ?, ?, 'historic', 1, 1)",
            [(row["title"], row["description"], row["keywords"]) for row in _historic_examples(4)],
        )
        conn.execute(
            "INSERT INTO articles(title, description, body_text, status, confidence) VALUES ('Proyecto solar aceptado', 'Energia renovable', 'Instalacion', 'accepted', .8)"
        )
        conn.execute(
            "INSERT INTO articles(title, description, body_text, status, confidence) VALUES ('Festival musical', 'Agenda', 'Artistas', 'rejected', .2)"
        )
        conn.execute(
            "INSERT INTO articles(title, description, body_text, status, confidence) VALUES ('Empresa instala paneles solares', 'Proyecto en zona industrial', 'Energia renovable', 'pending', .6)"
        )

        summary = train_learning_model(conn)
        updated = score_pending_articles(conn)
        persisted = load_learning_model(conn)
        row = conn.execute(
            """SELECT learning_score, learning_label, learning_reason,
                      learning_model_version, learning_reliability, learning_scored_at
               FROM articles WHERE status = 'pending'"""
        ).fetchone()

    assert summary["ready"] is True
    assert summary["schema_version"] == MODEL_SCHEMA_VERSION
    assert summary["score_kind"] == "ranking_affinity"
    assert summary["review_progress"]["accepted_remaining"] == 4
    assert persisted is not None and persisted["version"] == MODEL_VERSION
    assert updated == 1
    assert row["learning_score"] is not None
    assert row["learning_label"] == "revision"
    assert "Afinidad historica" in row["learning_reason"]
    assert row["learning_model_version"] == MODEL_VERSION
    assert row["learning_reliability"] is not None
    assert row["learning_scored_at"] is not None


def test_download_regenerates_model_and_scores_pending_articles(monkeypatch, tmp_path):
    from app import main

    db_path = tmp_path / "download-learning.sqlite3"
    export_dir = tmp_path / "exports"
    init_db(db_path)
    with get_conn(db_path) as conn:
        conn.executemany(
            "INSERT INTO articles(title, description, keywords, status, confidence, imported_from_excel) "
            "VALUES (?, ?, ?, 'historic', 1, 1)",
            [(row["title"], row["description"], row["keywords"]) for row in _historic_examples(4)],
        )
        conn.execute(
            "INSERT INTO articles(title, description, body_text, status, confidence) "
            "VALUES ('Empresa instala paneles solares', 'Proyecto en zona industrial', 'Energia renovable', 'pending', .6)"
        )

    monkeypatch.setattr(main, "get_conn", lambda: get_conn(db_path))
    monkeypatch.setattr(main, "settings", SimpleNamespace(export_dir=export_dir))

    response = main.download_learning_model()

    with get_conn(db_path) as conn:
        pending = conn.execute(
            "SELECT learning_score, learning_model_version, learning_scored_at "
            "FROM articles WHERE status = 'pending'"
        ).fetchone()

    assert Path(response.path).is_file()
    assert pending["learning_score"] is not None
    assert pending["learning_model_version"] == MODEL_VERSION
    assert pending["learning_scored_at"] is not None


def test_score_pending_articles_recalculates_more_than_500_rows(tmp_path):
    db_path = tmp_path / "learning.sqlite3"
    init_db(db_path)
    with get_conn(db_path) as conn:
        conn.executemany(
            "INSERT INTO articles(title, description, keywords, status, confidence, imported_from_excel) VALUES (?, ?, ?, 'historic', 1, 1)",
            [(row["title"], row["description"], row["keywords"]) for row in _historic_examples(4)],
        )
        conn.executemany(
            "INSERT INTO articles(title, description, body_text, status, confidence) VALUES (?, ?, ?, 'pending', .5)",
            [
                (f"Empresa instala paneles solares caso {index}", "Proyecto en zona industrial", "Energia renovable")
                for index in range(501)
            ],
        )
        train_learning_model(conn)

        updated = score_pending_articles(conn)
        scored = conn.execute(
            "SELECT COUNT(*) FROM articles WHERE status = 'pending' AND learning_score IS NOT NULL"
        ).fetchone()[0]
        review_labels = conn.execute(
            "SELECT COUNT(*) FROM articles WHERE status = 'pending' AND learning_label = 'revision'"
        ).fetchone()[0]

    assert updated == 501
    assert scored == 501
    assert review_labels == 501


def test_model_summary_exposes_review_progress_and_reliability():
    summary = model_summary(build_learning_model(_human_examples(accepted=1, rejected=4), _historic_examples()))

    assert summary["probability_ready"] is False
    assert summary["historic_examples"] == 12
    assert summary["review_progress"] == {
        "accepted": 1,
        "rejected": 4,
        "required_per_class": 5,
        "accepted_remaining": 4,
        "rejected_remaining": 1,
    }
    assert summary["reliability"]["level"] == "insufficient"


def _letters(number: int) -> str:
    result = []
    value = number
    while True:
        value, remainder = divmod(value, 26)
        result.append(chr(ord("a") + remainder))
        if value == 0:
            return "".join(reversed(result))
        value -= 1
