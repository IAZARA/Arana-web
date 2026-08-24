from __future__ import annotations

from fastapi import BackgroundTasks

from app import main
from app import pipeline
from app.db import get_conn, init_db
from app.pipeline import _candidate_exists, _insert_pending_article, create_job, run_update
from app.scraper import Candidate, ExtractedArticle
from app.schemas import UpdatePayload


def test_candidate_duplicate_is_detected_before_extraction(tmp_path):
    db_path = tmp_path / "pipeline.sqlite3"
    init_db(db_path)
    with get_conn(db_path) as conn:
        conn.execute(
            "INSERT INTO articles(title, url, canonical_url, status) VALUES (?, ?, ?, 'pending')",
            ("Noticia existente", "https://example.com/original", "https://example.com/original"),
        )

        assert _candidate_exists(conn, Candidate(url="https://example.com/original")) is True
        assert _candidate_exists(conn, Candidate(url="https://example.com/otra", title="Noticia existente")) is True
        assert _candidate_exists(conn, Candidate(url="https://example.com/nueva", title="Otra noticia")) is False


def test_update_does_not_extract_candidates_already_in_database(tmp_path, monkeypatch):
    db_path = tmp_path / "pipeline.sqlite3"
    init_db(db_path)
    with get_conn(db_path) as conn:
        conn.execute(
            "INSERT INTO articles(title, url, canonical_url, status) VALUES (?, ?, ?, 'pending')",
            ("Noticia existente", "https://example.com/original", "https://example.com/original"),
        )
        job_id = create_job(conn)

    monkeypatch.setattr(
        pipeline,
        "_collect_candidates",
        lambda conn, payload: [Candidate(url="https://example.com/original", title="Noticia existente")],
    )

    def fail_if_called(*args, **kwargs):
        raise AssertionError("extract_many no debe ejecutarse para duplicados conocidos")

    monkeypatch.setattr(pipeline, "extract_many", fail_if_called)

    run_update(job_id, {"max_articles": 10}, str(db_path))

    with get_conn(db_path) as conn:
        job = conn.execute("SELECT status, progress, message FROM jobs WHERE id = ?", (job_id,)).fetchone()
    assert job["status"] == "completed"
    assert job["progress"] == 100
    assert "No hay novedades" in job["message"]


def test_api_reuses_the_active_job_instead_of_starting_two(tmp_path, monkeypatch):
    db_path = tmp_path / "pipeline.sqlite3"
    init_db(db_path)
    monkeypatch.setattr(main, "get_conn", lambda: get_conn(db_path))

    first = main.update(UpdatePayload(), BackgroundTasks())
    second = main.update(UpdatePayload(), BackgroundTasks())

    assert first["already_running"] is False
    assert second == {"job_id": first["job_id"], "status": "queued", "already_running": True}
    with get_conn(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 1


def test_insert_records_learning_provenance(tmp_path):
    db_path = tmp_path / "pipeline.sqlite3"
    init_db(db_path)
    extracted = ExtractedArticle(
        url="https://example.com/a",
        canonical_url="https://example.com/a",
        title="Inauguran un parque solar",
        description="Proyecto energetico",
        body_text="La ciudad inauguro un parque de energia solar.",
        published="2026-01-02",
        media="Medio",
    )
    classification = {
        "article": {"title": extracted.title, "impact": "Media"},
        "confidence": 0.8,
        "learning": {
            "ready": True,
            "score": 0.71,
            "label": "revision",
            "reason": "Afinidad historica",
            "model_version": "arana-web-local-learning-v3",
            "reliability": {"score": 0.1},
        },
    }

    with get_conn(db_path) as conn:
        article_id = _insert_pending_article(conn, extracted, classification)
        row = conn.execute(
            "SELECT learning_model_version, learning_reliability, learning_scored_at FROM articles WHERE id = ?",
            (article_id,),
        ).fetchone()

    assert row["learning_model_version"] == "arana-web-local-learning-v3"
    assert row["learning_reliability"] == 0.1
    assert row["learning_scored_at"] is not None
