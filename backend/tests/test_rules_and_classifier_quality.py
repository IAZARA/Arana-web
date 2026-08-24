from __future__ import annotations

from app.ai_classifier import _normalize_classification, classify_locally
from app.db import get_conn, init_db
from app.rules import derive_date_fields, detect_language, extract_quantities, keyword_match
from app.scraper import ExtractedArticle


def _article(title: str, body: str) -> ExtractedArticle:
    return ExtractedArticle(
        url="https://example.com/noticia",
        canonical_url="https://example.com/noticia",
        title=title,
        description=None,
        body_text=body,
        published=None,
        media="Medio de prueba",
    )


def test_keyword_filter_uses_only_terms_from_the_current_execution():
    assert keyword_match("Crece la energia solar distribuida", ["energía solar"]) is True
    assert keyword_match("Restauración de bosques nativos", ["restauracion de bosques"]) is True
    assert keyword_match("Argentina impulsa la energia solar", ["energia solar argentina"]) is True
    assert keyword_match("Argentina impulsa la energia solar", ['"energia solar argentina"']) is False
    assert keyword_match("Resultados del torneo local", ["energía solar"]) is False
    assert keyword_match("Energia solar", []) is False


def test_language_detection_distinguishes_similar_spanish_and_portuguese_words():
    spanish = "La empresa realizo una operacion y fueron anunciados los resultados."
    portuguese = "A equipe realizou uma operacao; os equipamentos foram apreendidos."

    assert detect_language(spanish) == "ES"
    assert detect_language(portuguese) == "PT"


def test_quantity_parser_handles_thousands_and_decimal_locales():
    values = extract_quantities("Hallaron 0 kg, 1.500 kg, otros 1,500 kg, 1.5 kg y 1,5 kg.")

    assert values == [(1500.0, "KG"), (1500.0, "KG"), (1.5, "KG"), (1.5, "KG")]


def test_invalid_date_does_not_silently_become_today():
    result = derive_date_fields("fecha desconocida")

    assert result["Fecha"] is None
    assert result["Año"] is None


def test_local_classifier_uses_generic_entity_aliases_and_execution_queries(tmp_path):
    db_path = tmp_path / "rules.sqlite3"
    init_db(db_path)
    with get_conn(db_path) as conn:
        conn.executemany(
            "INSERT INTO entity_aliases(entity_type, alias, canonical) VALUES (?, ?, ?)",
            [
                ("Tecnologia", "panel fotovoltaico", "Panel fotovoltaico"),
                ("Infraestructura", "bateria", "Bateria"),
            ],
        )
        result = classify_locally(
            conn,
            _article(
                "Instalan paneles fotovoltaicos y baterias",
                "La cooperativa amplio su red de energia solar con panel fotovoltaico y bateria.",
            ),
            queries=["energia solar"],
        )

    details = {item["entity_name"]: item for item in result["entity_details"]}
    assert details["Panel fotovoltaico"]["entity_type"] == "Tecnologia"
    assert details["Bateria"]["entity_type"] == "Infraestructura"
    assert details["energia solar"]["entity_type"] == "Tema"


def test_local_classifier_does_not_invent_a_title_keyword_or_zero_detail(tmp_path):
    db_path = tmp_path / "rules.sqlite3"
    init_db(db_path)
    with get_conn(db_path) as conn:
        result = classify_locally(
            conn,
            _article("Resultados deportivos", "El equipo gano el torneo regional."),
            queries=["energia solar"],
        )

    assert result["article"]["keywords"] == ""
    assert result["article"]["relevance"] == "Baja"
    assert result["entity_details"] == []


def test_ai_normalization_preserves_zero_confidence_and_cleans_values(tmp_path):
    db_path = tmp_path / "rules.sqlite3"
    init_db(db_path)
    with get_conn(db_path) as conn:
        result = _normalize_classification(
            conn,
            _article("Nuevo parque eolico", "La ciudad inauguro un parque de energia eolica."),
            {
                "article": {
                    "title": ["valor", "invalido"],
                    "relevance": "alto",
                    "frequency": "invalida",
                    "impact": "Medio",
                    "language": "INVALID",
                    "keywords": ["energia eolica", "transicion energetica"],
                },
                "entity_details": [
                    {
                        "entity_type": "Tecnologia",
                        "entity_name": "Aerogenerador",
                        "quantity": -4,
                        "actor": {"bad": "shape"},
                    },
                    {"entity_type": "Organizacion", "entity_name": "Cooperativa", "quantity": 0},
                ],
                "confidence": 0,
            },
            "Proveedor de prueba",
            queries=["energia eolica"],
        )

    assert result["confidence"] == 0
    assert result["article"]["title"] == "Nuevo parque eolico"
    assert result["article"]["relevance"] == "Alta"
    assert result["article"]["frequency"] == "Media"
    assert result["article"]["impact"] == "Media"
    assert result["article"]["language"] == "ES"
    assert result["article"]["keywords"] == "energia eolica, transicion energetica"
    assert result["entity_details"][0]["quantity"] is None
    assert result["entity_details"][0]["actor"] is None
    assert result["entity_details"][1]["quantity"] is None
