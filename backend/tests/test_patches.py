from __future__ import annotations

from app import main
from app.db import get_conn, init_db
from app.schemas import ArticlePatch, DetailPatch


def test_article_and_detail_fields_can_be_explicitly_cleared(tmp_path, monkeypatch):
    db_path = tmp_path / "patches.sqlite3"
    init_db(db_path)
    with get_conn(db_path) as conn:
        conn.execute(
            "INSERT INTO articles(title, description, status) VALUES ('Titulo', 'Descripcion', 'pending')"
        )
        article_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        conn.execute(
            "INSERT INTO entity_details(article_id, quantity, unit) VALUES (?, 4, 'kg')",
            (article_id,),
        )
        detail_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]

    monkeypatch.setattr(main, "get_conn", lambda: get_conn(db_path))

    article = main.patch_article(article_id, ArticlePatch(description=None))
    detail = main.patch_detail(detail_id, DetailPatch(quantity=None, unit=None))

    assert article["description"] is None
    assert detail["quantity"] is None
    assert detail["unit"] is None


def test_text_edits_refresh_pending_scores_and_retrain_reviewed_examples(tmp_path, monkeypatch):
    db_path = tmp_path / "patch-learning.sqlite3"
    init_db(db_path)
    with get_conn(db_path) as conn:
        conn.execute("INSERT INTO articles(title, status) VALUES ('Pendiente', 'pending')")
        pending_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        conn.execute("INSERT INTO articles(title, status) VALUES ('Aceptada', 'accepted')")
        accepted_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]

    calls: list[str] = []
    monkeypatch.setattr(main, "get_conn", lambda: get_conn(db_path))
    monkeypatch.setattr(main, "train_learning_model", lambda conn: calls.append("train") or {})
    monkeypatch.setattr(main, "score_pending_articles", lambda conn: calls.append("score") or 1)

    main.patch_article(pending_id, ArticlePatch(keywords="energia solar"))
    assert calls == ["score"]

    calls.clear()
    updated = main.patch_article(accepted_id, ArticlePatch(title="  Aceptada corregida  "))
    assert calls == ["train", "score"]
    assert updated["title"] == "Aceptada corregida"


def test_database_initialization_turns_unknown_zero_quantities_into_null(tmp_path):
    db_path = tmp_path / "unknown-placeholders.sqlite3"
    init_db(db_path)
    with get_conn(db_path) as conn:
        conn.execute("INSERT INTO articles(title, status) VALUES ('Noticia', 'pending')")
        article_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        conn.execute(
            "INSERT INTO entity_details(article_id, quantity, unit) VALUES (?, 0, 'Sin datos')",
            (article_id,),
        )

    init_db(db_path)

    with get_conn(db_path) as conn:
        detail = conn.execute(
            "SELECT quantity, unit FROM entity_details WHERE article_id = ?",
            (article_id,),
        ).fetchone()
    assert detail["quantity"] is None
    assert detail["unit"] is None
