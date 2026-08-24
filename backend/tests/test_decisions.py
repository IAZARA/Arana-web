from __future__ import annotations

import pytest

from app import main
from app.db import get_conn, init_db
from app.schemas import DecisionPayload


def _decision_fixture(tmp_path, monkeypatch):
    db_path = tmp_path / "decisions.sqlite3"
    init_db(db_path)
    with get_conn(db_path) as conn:
        conn.execute(
            "INSERT INTO sources(name, url, trust_score) VALUES ('Medio', 'https://medio.example', 0.5)"
        )
        source_id = int(conn.execute("SELECT last_insert_rowid()").fetchone()[0])
        conn.execute(
            """
            INSERT INTO articles(title, media, keywords, status, confidence, source_id)
            VALUES ('Inauguran un parque solar', 'Medio A', 'energia solar', 'pending', 0.8, ?)
            """,
            (source_id,),
        )
        article_id = int(conn.execute("SELECT last_insert_rowid()").fetchone()[0])

    monkeypatch.setattr(main, "get_conn", lambda db_path_override=None: get_conn(db_path))
    monkeypatch.setattr(main, "train_learning_model", lambda conn: {"ready": True})
    monkeypatch.setattr(main, "score_pending_articles", lambda conn: 0)
    return db_path, article_id, source_id


def _feedback(conn):
    return {
        (row["kind"], row["key"]): (row["accepted_count"], row["rejected_count"])
        for row in conn.execute(
            "SELECT kind, key, accepted_count, rejected_count FROM feedback_stats"
        ).fetchall()
    }


def test_decisions_are_idempotent_and_reversible_with_audit_events(tmp_path, monkeypatch):
    db_path, article_id, source_id = _decision_fixture(tmp_path, monkeypatch)

    first = main.decide_article(
        article_id,
        DecisionPayload(decision="accepted", reviewer="Ana", reason="Confirmada"),
    )
    assert first["status"] == "accepted"

    main.decide_article(
        article_id,
        DecisionPayload(decision="accepted", reviewer="Ana", reason="Misma decision"),
    )
    with get_conn(db_path) as conn:
        source = conn.execute("SELECT * FROM sources WHERE id = ?", (source_id,)).fetchone()
        assert (source["accepted_count"], source["rejected_count"]) == (1, 0)
        assert source["trust_score"] == pytest.approx(0.53)
        assert _feedback(conn) == {
            ("media", "Medio A"): (1, 0),
            ("keyword", "energia solar"): (1, 0),
        }
        events = conn.execute(
            "SELECT decision, effects_active FROM decision_events WHERE article_id = ? ORDER BY id",
            (article_id,),
        ).fetchall()
        assert [(row["decision"], row["effects_active"]) for row in events] == [
            ("accepted", 1),
            ("accepted", 0),
        ]
        conn.execute(
            "UPDATE articles SET media = 'Medio B', keywords = 'baterias' WHERE id = ?",
            (article_id,),
        )

    main.decide_article(
        article_id,
        DecisionPayload(decision="rejected", reviewer="Luis", reason="Correccion"),
    )
    with get_conn(db_path) as conn:
        source = conn.execute("SELECT * FROM sources WHERE id = ?", (source_id,)).fetchone()
        assert (source["accepted_count"], source["rejected_count"]) == (0, 1)
        assert source["trust_score"] == pytest.approx(0.46)
        assert _feedback(conn) == {
            ("media", "Medio B"): (0, 1),
            ("keyword", "baterias"): (0, 1),
        }

    final = main.decide_article(
        article_id,
        DecisionPayload(decision="accepted", reviewer="Ana", reason="Restaurada"),
    )
    assert final["status"] == "accepted"
    assert final["validation_reason"] == "Restaurada"
    with get_conn(db_path) as conn:
        source = conn.execute("SELECT * FROM sources WHERE id = ?", (source_id,)).fetchone()
        assert (source["accepted_count"], source["rejected_count"]) == (1, 0)
        assert source["trust_score"] == pytest.approx(0.53)
        assert _feedback(conn) == {
            ("media", "Medio B"): (1, 0),
            ("keyword", "baterias"): (1, 0),
        }
        events = conn.execute(
            "SELECT decision, effects_active FROM decision_events WHERE article_id = ? ORDER BY id",
            (article_id,),
        ).fetchall()
        assert len(events) == 4
        assert sum(int(row["effects_active"]) for row in events) == 1
        assert events[-1]["decision"] == "accepted"
        assert events[-1]["effects_active"] == 1


def test_decision_and_learning_updates_roll_back_together(tmp_path, monkeypatch):
    db_path, article_id, source_id = _decision_fixture(tmp_path, monkeypatch)

    def fail_training(conn):
        raise RuntimeError("training failed")

    monkeypatch.setattr(main, "train_learning_model", fail_training)
    with pytest.raises(RuntimeError, match="training failed"):
        main.decide_article(
            article_id,
            DecisionPayload(decision="accepted", reviewer="Ana", reason="Confirmada"),
        )

    with get_conn(db_path) as conn:
        article = conn.execute("SELECT status FROM articles WHERE id = ?", (article_id,)).fetchone()
        source = conn.execute("SELECT * FROM sources WHERE id = ?", (source_id,)).fetchone()
        event_count = conn.execute("SELECT COUNT(*) AS count FROM decision_events").fetchone()["count"]
        feedback_count = conn.execute("SELECT COUNT(*) AS count FROM feedback_stats").fetchone()["count"]
    assert article["status"] == "pending"
    assert (source["accepted_count"], source["rejected_count"]) == (0, 0)
    assert source["trust_score"] == pytest.approx(0.5)
    assert event_count == 0
    assert feedback_count == 0
