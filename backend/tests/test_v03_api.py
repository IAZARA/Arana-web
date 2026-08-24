from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app import main
from app.db import get_conn, init_db
from app.diagnostics import url_fingerprint
from app.schemas import BulkDecisionPayload, DecisionPayload


@pytest.fixture
def api_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_path = tmp_path / "api-v03.sqlite3"
    init_db(db_path)
    monkeypatch.setattr(main, "get_conn", lambda db_path_override=None: get_conn(db_path))
    monkeypatch.setattr(
        main,
        "settings",
        replace(
            main.settings,
            db_path=db_path,
            export_dir=tmp_path / "exports",
            auto_import_excel=False,
        ),
    )
    monkeypatch.setattr(main, "train_learning_model", lambda conn: {"ready": True})
    monkeypatch.setattr(main, "score_pending_articles", lambda conn: 0)
    client = TestClient(main.app)
    yield db_path, client
    client.close()


def _insert_source(
    db_path: Path,
    *,
    name: str = "Agencia Alpha",
    url: str = "https://alpha.example",
    trust_score: float = 0.6,
) -> int:
    with get_conn(db_path) as conn:
        conn.execute(
            "INSERT INTO sources(name, url, trust_score) VALUES (?, ?, ?)",
            (name, url, trust_score),
        )
        return int(conn.execute("SELECT last_insert_rowid()").fetchone()[0])


def _insert_article(
    db_path: Path,
    *,
    title: str,
    source_id: int | None = None,
    status: str = "pending",
    media: str = "Agencia Alpha",
    publication_date: str = "2026-07-20",
    country: str = "Colombia",
    confidence: float = 0.8,
    affinity: float = 0.7,
    entity: str | None = "Panel solar",
    keywords: str = "energia, puerto",
    body_text: str | None = None,
) -> int:
    with get_conn(db_path) as conn:
        conn.execute(
            """
            INSERT INTO articles(
              title, description, body_text, publication_date, media, country_origin,
              status, confidence, learning_score, source_id, keywords, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                title,
                f"Descripcion completa de {title}",
                body_text or f"Texto completo privado de {title}",
                publication_date,
                media,
                country,
                status,
                confidence,
                affinity,
                source_id,
                keywords,
                f"{publication_date} 10:00:00",
                f"{publication_date} 10:00:00",
            ),
        )
        article_id = int(conn.execute("SELECT last_insert_rowid()").fetchone()[0])
        if entity:
            conn.execute(
                "INSERT INTO entity_details(article_id, entity_type, entity_name) VALUES (?, 'tecnologia', ?)",
                (article_id, entity),
            )
        return article_id


def _create_group(
    db_path: Path,
    primary_id: int,
    copies: list[tuple[int, float]],
    *,
    status: str = "possible",
) -> int:
    with get_conn(db_path) as conn:
        conn.execute(
            "INSERT INTO story_groups(primary_article_id, status, max_similarity) VALUES (?, ?, ?)",
            (primary_id, status, max(score for _, score in copies)),
        )
        group_id = int(conn.execute("SELECT last_insert_rowid()").fetchone()[0])
        conn.execute(
            """
            INSERT INTO story_group_members(group_id, article_id, similarity, is_primary)
            VALUES (?, ?, 1, 1)
            """,
            (group_id, primary_id),
        )
        conn.executemany(
            """
            INSERT INTO story_group_members(group_id, article_id, similarity, is_primary)
            VALUES (?, ?, ?, 0)
            """,
            [(group_id, article_id, score) for article_id, score in copies],
        )
        return group_id


def test_duplicate_reason_validation_and_bulk_payload_rules() -> None:
    payload = DecisionPayload(
        decision=" REJECTED ",
        reviewer=" Ana ",
        reason=" Es otra version ",
        reason_code="duplicate",
    )
    assert payload.decision == "rejected"
    assert payload.reviewer == "Ana"
    assert payload.reason == "Es otra version"
    assert payload.reason_code == "duplicate"

    with pytest.raises(ValidationError):
        DecisionPayload(decision="accepted", reason_code="duplicate")
    with pytest.raises(ValidationError):
        DecisionPayload(decision="rejected", reason=" ", reason_code="duplicate")

    bulk = BulkDecisionPayload(
        article_ids=[3, 1, 3],
        decision="rejected",
        reason="Fuera de alcance",
    )
    assert bulk.article_ids == [3, 1]
    with pytest.raises(ValidationError):
        BulkDecisionPayload(article_ids=[1], decision="accepted")


def test_duplicate_decision_does_not_change_feedback_source_or_model(
    api_db, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path, client = api_db
    source_id = _insert_source(db_path, trust_score=0.64)
    article_id = _insert_article(
        db_path,
        title="Cable sindicado sobre una planta solar",
        source_id=source_id,
        media="Agencia Alpha",
        keywords="energia, puerto",
    )
    model_calls: list[str] = []
    monkeypatch.setattr(
        main,
        "train_learning_model",
        lambda conn: model_calls.append("train") or {"ready": True},
    )
    monkeypatch.setattr(
        main,
        "score_pending_articles",
        lambda conn: model_calls.append("score") or 0,
    )

    response = client.post(
        f"/api/articles/{article_id}/decision",
        json={
            "decision": "rejected",
            "reviewer": "Ana",
            "reason": "Copia sindicada de la noticia principal",
            "reason_code": "duplicate",
        },
    )

    assert response.status_code == 200, response.text
    with get_conn(db_path) as conn:
        article = conn.execute(
            "SELECT status, decision_reason_code FROM articles WHERE id = ?",
            (article_id,),
        ).fetchone()
        source = conn.execute(
            "SELECT trust_score, accepted_count, rejected_count FROM sources WHERE id = ?",
            (source_id,),
        ).fetchone()
        event = conn.execute(
            """
            SELECT reason_code, source_trust_delta, effects_active
            FROM decision_events WHERE article_id = ?
            """,
            (article_id,),
        ).fetchone()
        assert tuple(article) == ("rejected", "duplicate")
        assert tuple(source) == pytest.approx((0.64, 0, 0))
        assert conn.execute("SELECT COUNT(*) FROM feedback_stats").fetchone()[0] == 0
        assert tuple(event) == ("duplicate", 0.0, 0)
    assert model_calls == []


def test_article_filters_sort_pagination_and_summary_detail_split(api_db) -> None:
    db_path, client = api_db
    alpha_id = _insert_source(db_path)
    beta_id = _insert_source(
        db_path,
        name="Agencia Beta",
        url="https://beta.example",
    )
    lower_affinity_id = _insert_article(
        db_path,
        title="Proyecto en puerto instala nuevos paneles solares",
        source_id=alpha_id,
        publication_date="2026-07-10",
        confidence=0.92,
        affinity=0.75,
        body_text="CUERPO QUE SOLO DEBE ESTAR EN EL DETALLE",
    )
    higher_affinity_id = _insert_article(
        db_path,
        title="Proyecto en puerto suma otra planta fotovoltaica",
        source_id=alpha_id,
        publication_date="2026-07-11",
        confidence=0.84,
        affinity=0.91,
    )
    no_group_id = _insert_article(
        db_path,
        title="Operativo en puerto sin coincidencias",
        source_id=alpha_id,
        publication_date="2026-07-11",
        confidence=0.88,
        affinity=0.88,
    )
    _insert_article(
        db_path,
        title="Operativo en puerto de otro pais",
        source_id=beta_id,
        media="Agencia Beta",
        publication_date="2026-07-11",
        country="Peru",
        confidence=0.9,
        affinity=0.9,
    )
    _insert_article(
        db_path,
        title="Operativo en puerto ya revisado",
        source_id=alpha_id,
        status="accepted",
        publication_date="2026-07-11",
        confidence=0.9,
        affinity=0.9,
    )
    _create_group(db_path, lower_affinity_id, [(higher_affinity_id, 0.94)])

    response = client.get(
        "/api/articles",
        params={
            "status": "pending",
            "search": "puerto",
            "date_from": "2026-07-10",
            "date_to": "2026-07-11",
            "country": "Colombia",
            "entity": "Panel solar",
            "source_id": alpha_id,
            "source": "Agencia Alpha",
            "confidence_min": 0.8,
            "confidence_max": 0.95,
            "affinity_min": 0.7,
            "affinity_max": 0.95,
            "has_duplicates": "true",
            "sort": "affinity",
            "order": "desc",
            "limit": 1,
            "offset": 1,
        },
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["total"] == 2
    assert payload["limit"] == 1
    assert payload["offset"] == 1
    assert [item["id"] for item in payload["items"]] == [lower_affinity_id]
    summary = payload["items"][0]
    assert summary["detail_count"] == 1
    assert "body_text" not in summary
    assert "entity_details" not in summary
    assert no_group_id not in {item["id"] for item in payload["items"]}

    detail_response = client.get(f"/api/articles/{lower_affinity_id}")
    assert detail_response.status_code == 200, detail_response.text
    detail = detail_response.json()
    assert detail["body_text"] == "CUERPO QUE SOLO DEBE ESTAR EN EL DETALLE"
    assert len(detail["entity_details"]) == 1
    assert detail["story_group"]["status"] == "possible"
    assert detail["story_group"]["member_count"] == 2
    assert {member["id"] for member in detail["story_group"]["members"]} == {
        lower_affinity_id,
        higher_affinity_id,
    }


def test_articles_preserve_v02_limit_contract_and_priority_direction(api_db) -> None:
    db_path, client = api_db
    low_id = _insert_article(
        db_path,
        title="Prioridad baja",
        affinity=0.2,
        confidence=0.3,
        publication_date="2026-07-10",
    )
    middle_id = _insert_article(
        db_path,
        title="Prioridad media",
        affinity=0.5,
        confidence=0.5,
        publication_date="2026-07-11",
    )
    high_id = _insert_article(
        db_path,
        title="Prioridad alta",
        affinity=0.9,
        confidence=0.8,
        publication_date="2026-07-12",
    )

    default_response = client.get("/api/articles", params={"status": "pending"})
    expanded_limit_response = client.get(
        "/api/articles",
        params={"status": "pending", "limit": 1000},
    )
    ascending = client.get(
        "/api/articles",
        params={"status": "pending", "sort": "priority", "order": "asc"},
    )
    descending = client.get(
        "/api/articles",
        params={"status": "pending", "sort": "priority", "order": "desc"},
    )

    assert default_response.status_code == 200
    assert default_response.json()["limit"] == 150
    assert expanded_limit_response.status_code == 200
    assert expanded_limit_response.json()["limit"] == 1000
    assert [item["id"] for item in ascending.json()["items"]] == [
        low_id,
        middle_id,
        high_id,
    ]
    assert [item["id"] for item in descending.json()["items"]] == [
        high_id,
        middle_id,
        low_id,
    ]


def test_possible_duplicate_filter_excludes_confirmed_groups(api_db) -> None:
    db_path, client = api_db
    primary_id = _insert_article(db_path, title="Version principal confirmada")
    copy_id = _insert_article(db_path, title="Copia ya confirmada")
    _create_group(db_path, primary_id, [(copy_id, 0.96)], status="confirmed")

    response = client.get(
        "/api/articles",
        params={"status": "pending", "has_duplicates": "true"},
    )

    assert response.status_code == 200, response.text
    assert response.json()["items"] == []


def test_bulk_rejection_updates_valid_ids_and_reports_missing_ones(api_db) -> None:
    db_path, client = api_db
    source_id = _insert_source(db_path)
    first_id = _insert_article(db_path, title="Primera noticia", source_id=source_id)
    second_id = _insert_article(db_path, title="Segunda noticia", source_id=source_id)
    missing_id = 999_999

    response = client.post(
        "/api/articles/bulk-decision",
        json={
            "article_ids": [first_id, second_id, second_id, missing_id],
            "decision": "rejected",
            "reviewer": "Equipo editorial",
            "reason": "No corresponde al alcance tematico",
            "reason_code": "out_of_scope",
        },
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["updated"] == 2
    assert {item["id"] for item in payload["items"]} == {first_id, second_id}
    assert len(payload["failed"]) == 1
    assert str(missing_id) in str(payload["failed"][0])
    with get_conn(db_path) as conn:
        articles = conn.execute(
            """
            SELECT id, status, decision_reason_code FROM articles
            WHERE id IN (?, ?) ORDER BY id
            """,
            (first_id, second_id),
        ).fetchall()
        assert [tuple(row) for row in articles] == [
            (first_id, "rejected", "out_of_scope"),
            (second_id, "rejected", "out_of_scope"),
        ]
        assert conn.execute(
            "SELECT COUNT(*) FROM decision_events WHERE reason_code = 'out_of_scope'"
        ).fetchone()[0] == 2

    invalid = client.post(
        "/api/articles/bulk-decision",
        json={
            "article_ids": [first_id],
            "decision": "accepted",
            "reviewer": "Equipo editorial",
        },
    )
    assert invalid.status_code == 422


def test_confirm_story_group_rejects_only_copies_without_learning_effects(
    api_db, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path, client = api_db
    source_id = _insert_source(db_path, trust_score=0.61)
    primary_id = _insert_article(db_path, title="Noticia principal", source_id=source_id)
    first_copy_id = _insert_article(db_path, title="Primera copia", source_id=source_id)
    second_copy_id = _insert_article(db_path, title="Segunda copia", source_id=source_id)
    group_id = _create_group(
        db_path,
        primary_id,
        [(first_copy_id, 0.97), (second_copy_id, 0.93)],
    )
    with get_conn(db_path) as conn:
        conn.execute(
            """
            INSERT INTO feedback_stats(kind, key, accepted_count, rejected_count, weight)
            VALUES ('media', 'senal previa', 3, 1, 0.5)
            """
        )
        before_feedback = [tuple(row) for row in conn.execute("SELECT * FROM feedback_stats")]

    model_calls: list[str] = []
    monkeypatch.setattr(
        main,
        "train_learning_model",
        lambda conn: model_calls.append("train") or {"ready": True},
    )
    monkeypatch.setattr(
        main,
        "score_pending_articles",
        lambda conn: model_calls.append("score") or 0,
    )

    response = client.post(
        f"/api/story-groups/{group_id}/confirm",
        json={
            "reviewer": "Ana",
            "reason": "Versiones sindicadas confirmadas",
        },
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["id"] == group_id
    assert payload["status"] == "confirmed"
    assert payload["member_count"] == 3
    with get_conn(db_path) as conn:
        group = conn.execute(
            "SELECT status, confirmed_by, confirmed_at FROM story_groups WHERE id = ?",
            (group_id,),
        ).fetchone()
        assert group["status"] == "confirmed"
        assert group["confirmed_by"] == "Ana"
        assert group["confirmed_at"] is not None

        states = conn.execute(
            """
            SELECT id, status, decision_reason_code FROM articles
            WHERE id IN (?, ?, ?) ORDER BY id
            """,
            (primary_id, first_copy_id, second_copy_id),
        ).fetchall()
        assert [tuple(row) for row in states] == [
            (primary_id, "pending", None),
            (first_copy_id, "rejected", "duplicate"),
            (second_copy_id, "rejected", "duplicate"),
        ]
        events = conn.execute(
            """
            SELECT article_id, reason_code, effects_active, source_trust_delta
            FROM decision_events ORDER BY article_id
            """
        ).fetchall()
        assert [tuple(row) for row in events] == [
            (first_copy_id, "duplicate", 0, 0.0),
            (second_copy_id, "duplicate", 0, 0.0),
        ]
        source = conn.execute(
            "SELECT trust_score, accepted_count, rejected_count FROM sources WHERE id = ?",
            (source_id,),
        ).fetchone()
        assert tuple(source) == pytest.approx((0.61, 0, 0))
        assert [tuple(row) for row in conn.execute("SELECT * FROM feedback_stats")] == before_feedback
    assert model_calls == []


def _insert_job(
    db_path: Path,
    *,
    status: str,
    created_at: str,
    counters: dict[str, int],
    message: str,
) -> int:
    columns = [
        "discovered_count",
        "duplicate_count",
        "extracted_count",
        "irrelevant_count",
        "classified_count",
        "saved_count",
        "failed_count",
    ]
    with get_conn(db_path) as conn:
        conn.execute(
            f"""
            INSERT INTO jobs(
              status, progress, message, errors_json, created_at, finished_at,
              {', '.join(columns)}
            )
            VALUES (?, 100, ?, '[]', ?, ?, {', '.join('?' for _ in columns)})
            """,
            (
                status,
                message,
                created_at,
                created_at,
                *(counters.get(column, 0) for column in columns),
            ),
        )
        return int(conn.execute("SELECT last_insert_rowid()").fetchone()[0])


def _insert_job_item(
    db_path: Path,
    *,
    job_id: int,
    source_id: int,
    stage: str,
    suffix: str,
    error_category: str | None = None,
    error_message: str | None = None,
) -> None:
    with get_conn(db_path) as conn:
        conn.execute(
            """
            INSERT INTO job_items(
              job_id, url, url_fingerprint, source_id, stage, error_category, error_message
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                job_id,
                f"https://news.example/{suffix}",
                url_fingerprint(f"https://news.example/{suffix}"),
                source_id,
                stage,
                error_category,
                error_message,
            ),
        )


def test_jobs_history_and_detail_include_counters_items_and_incidents(api_db) -> None:
    db_path, client = api_db
    source_id = _insert_source(db_path)
    old_job = _insert_job(
        db_path,
        status="completed",
        created_at="2026-07-19 08:00:00",
        message="Proceso anterior",
        counters={"discovered_count": 1, "saved_count": 1},
    )
    recent_job = _insert_job(
        db_path,
        status="failed",
        created_at="2026-07-21 08:00:00",
        message="Proceso con una incidencia",
        counters={
            "discovered_count": 5,
            "duplicate_count": 1,
            "extracted_count": 3,
            "irrelevant_count": 1,
            "classified_count": 2,
            "saved_count": 1,
            "failed_count": 1,
        },
    )
    for stage in ("saved", "classified", "duplicate", "irrelevant"):
        _insert_job_item(
            db_path,
            job_id=recent_job,
            source_id=source_id,
            stage=stage,
            suffix=stage,
        )
    _insert_job_item(
        db_path,
        job_id=recent_job,
        source_id=source_id,
        stage="failed",
        suffix="failed",
        error_category="http",
        error_message="HTTP 503 del medio",
    )

    history_response = client.get("/api/jobs", params={"limit": 1, "offset": 0})
    assert history_response.status_code == 200, history_response.text
    history = history_response.json()
    assert history["total"] == 2
    assert history["limit"] == 1
    assert history["offset"] == 0
    assert [job["id"] for job in history["items"]] == [recent_job]

    detail_response = client.get(f"/api/jobs/{recent_job}")
    assert detail_response.status_code == 200, detail_response.text
    detail = detail_response.json()
    assert detail["id"] == recent_job
    assert detail["status"] == "failed"
    assert detail["counters"]["discovered"] == 5
    assert detail["counters"]["duplicate"] == 1
    assert detail["counters"]["saved"] == 1
    assert detail["counters"]["failed"] == 1
    assert len(detail["items"]) == 5
    assert len(detail["incidents"]) == 1
    assert detail["incidents"][0]["stage"] == "failed"
    assert detail["incidents"][0]["error_category"] == "http"
    assert detail["incidents"][0]["error_message"] == "HTTP 503 del medio"

    assert client.get(f"/api/jobs/{max(old_job, recent_job) + 999}").status_code == 404


def test_source_metrics_aggregate_only_that_sources_job_items(api_db) -> None:
    db_path, client = api_db
    source_id = _insert_source(db_path)
    other_source_id = _insert_source(
        db_path,
        name="Agencia Beta",
        url="https://beta.example",
    )
    with get_conn(db_path) as conn:
        conn.execute(
            "UPDATE sources SET last_checked_at = '2026-07-21 09:30:00' WHERE id = ?",
            (source_id,),
        )
    first_job = _insert_job(
        db_path,
        status="completed",
        created_at="2026-07-20 08:00:00",
        message="Primero",
        counters={},
    )
    second_job = _insert_job(
        db_path,
        status="completed",
        created_at="2026-07-21 08:00:00",
        message="Segundo",
        counters={},
    )
    stages = ["saved", "classified", "duplicate", "failed", "irrelevant"]
    for index, stage in enumerate(stages):
        _insert_job_item(
            db_path,
            job_id=first_job if index < 2 else second_job,
            source_id=source_id,
            stage=stage,
            suffix=f"alpha-{stage}",
            error_category="timeout" if stage == "failed" else None,
            error_message="Tiempo agotado" if stage == "failed" else None,
        )
    _insert_job_item(
        db_path,
        job_id=second_job,
        source_id=other_source_id,
        stage="failed",
        suffix="beta-failed",
    )

    response = client.get(f"/api/sources/{source_id}/metrics")

    assert response.status_code == 200, response.text
    metrics: dict[str, Any] = response.json()
    assert metrics["id"] == source_id
    assert metrics["name"] == "Agencia Alpha"
    assert metrics["found"] == 5
    assert metrics["new"] == 4
    assert metrics["duplicate"] == 1
    assert metrics["relevant"] == 2
    assert metrics["failed"] == 1
    assert metrics["last_checked"] == "2026-07-21 09:30:00"
    assert {job["id"] for job in metrics["recent_jobs"]} == {first_job, second_job}
    assert client.get(f"/api/sources/{other_source_id + 999}/metrics").status_code == 404
