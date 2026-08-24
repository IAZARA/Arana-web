from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

import app.story_similarity as similarity_module
from app.db import SCHEMA, get_conn, init_db
from app.migrations import MIGRATIONS
from app.story_similarity import (
    SIMILARITY_THRESHOLD,
    group_similar_article,
    story_group_for_article,
    story_similarity,
)


def _create_handcrafted_initial_database(path: Path) -> None:
    """Create the initial tables without any numbered-migration state."""

    conn = sqlite3.connect(path)
    try:
        conn.executescript(
            """
            PRAGMA foreign_keys = ON;

            CREATE TABLE jobs (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              status TEXT NOT NULL,
              progress INTEGER NOT NULL DEFAULT 0,
              message TEXT,
              errors_json TEXT NOT NULL DEFAULT '[]',
              created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
              finished_at TEXT
            );

            CREATE TABLE sources (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              name TEXT NOT NULL,
              url TEXT NOT NULL UNIQUE,
              enabled INTEGER NOT NULL DEFAULT 1,
              trust_score REAL NOT NULL DEFAULT 0.5,
              accepted_count INTEGER NOT NULL DEFAULT 0,
              rejected_count INTEGER NOT NULL DEFAULT 0,
              last_checked_at TEXT,
              created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE articles (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              article_code TEXT UNIQUE,
              title TEXT NOT NULL,
              media TEXT,
              canonical_url TEXT,
              status TEXT NOT NULL DEFAULT 'pending',
              source_id INTEGER REFERENCES sources(id),
              created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE decision_events (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              article_id INTEGER NOT NULL REFERENCES articles(id) ON DELETE CASCADE,
              previous_decision TEXT,
              decision TEXT NOT NULL,
              reviewer TEXT NOT NULL,
              reason TEXT,
              feedback_media TEXT,
              feedback_keywords TEXT,
              source_id INTEGER REFERENCES sources(id) ON DELETE SET NULL,
              source_trust_delta REAL NOT NULL DEFAULT 0,
              effects_active INTEGER NOT NULL DEFAULT 0,
              created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            INSERT INTO jobs(status, progress, message)
            VALUES ('completed', 100, 'initial row');
            INSERT INTO articles(article_code, title, media, canonical_url, status)
            VALUES ('SEED-1', 'Articulo preservado', 'Archivo', 'https://example.test/seed', 'accepted');
            """
        )
        conn.commit()
    finally:
        conn.close()


def test_init_db_migrates_a_handcrafted_database_in_numbered_order(tmp_path: Path) -> None:
    db_path = tmp_path / "arana-web-initial.sqlite3"
    _create_handcrafted_initial_database(db_path)

    init_db(db_path)

    with get_conn(db_path) as conn:
        migrations = conn.execute(
            "SELECT version, name FROM schema_migrations ORDER BY version"
        ).fetchall()
        assert [(row["version"], row["name"]) for row in migrations] == [
            (1, "initial schema"),
            (2, "review queue"),
            (3, "integrity hardening"),
            (4, "generic entity model"),
        ]

        table_names = {
            row["name"]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        assert {
            "story_groups",
            "story_group_members",
            "job_items",
            "entity_details",
            "entity_aliases",
            "imported_rows",
        } <= table_names

        job_columns = {row["name"] for row in conn.execute("PRAGMA table_info(jobs)")}
        assert {
            "discovered_count",
            "duplicate_count",
            "extracted_count",
            "irrelevant_count",
            "classified_count",
            "saved_count",
            "failed_count",
        } <= job_columns
        article_columns = {row["name"] for row in conn.execute("PRAGMA table_info(articles)")}
        event_columns = {
            row["name"] for row in conn.execute("PRAGMA table_info(decision_events)")
        }
        job_item_columns = {
            row["name"] for row in conn.execute("PRAGMA table_info(job_items)")
        }
        imported_columns = {
            row["name"] for row in conn.execute("PRAGMA table_info(imported_rows)")
        }
        entity_columns = {
            row["name"] for row in conn.execute("PRAGMA table_info(entity_details)")
        }
        assert "decision_reason_code" in article_columns
        assert "location" in article_columns
        assert "reason_code" in event_columns
        assert "url_fingerprint" in job_item_columns
        assert "article_id" in imported_columns
        assert {"entity_type", "entity_name", "quantity", "unit", "actor", "location"} <= entity_columns

        seeded_article = conn.execute(
            "SELECT article_code, title, status FROM articles WHERE article_code = 'SEED-1'"
        ).fetchone()
        seeded_job = conn.execute("SELECT message, saved_count FROM jobs WHERE id = 1").fetchone()
        assert tuple(seeded_article) == ("SEED-1", "Articulo preservado", "accepted")
        assert tuple(seeded_job) == ("initial row", 0)

    # Reopening an already migrated database must neither rerun nor duplicate a migration.
    init_db(db_path)
    with get_conn(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0] == 4
        assert conn.execute("SELECT COUNT(*) FROM articles WHERE article_code = 'SEED-1'").fetchone()[0] == 1


def test_pending_migrations_upgrade_interim_data_without_loss(tmp_path: Path) -> None:
    db_path = tmp_path / "arana-web-interim.sqlite3"
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        conn.executescript(SCHEMA)
        MIGRATIONS[1][2](conn)
        conn.execute(
            """
            CREATE TABLE schema_migrations (
              version INTEGER PRIMARY KEY,
              name TEXT NOT NULL,
              applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        conn.executemany(
            "INSERT INTO schema_migrations(version, name) VALUES (?, ?)",
            [(1, MIGRATIONS[0][1]), (2, MIGRATIONS[1][1])],
        )
        conn.execute("INSERT INTO jobs(status, progress) VALUES ('completed', 100)")
        conn.execute(
            "INSERT INTO job_items(job_id, url, stage) VALUES (1, 'https://news.example/article', 'saved')"
        )
        article_ids: list[int] = []
        for title in ("A", "B", "Importada sin codigo"):
            conn.execute(
                """
                INSERT INTO articles(title, status, imported_from_excel)
                VALUES (?, 'historic', 1)
                """,
                (title,),
            )
            article_ids.append(int(conn.execute("SELECT last_insert_rowid()").fetchone()[0]))
        conn.execute(
            "INSERT INTO imported_rows(row_order, article_code, article_id, row_json) VALUES (2, NULL, ?, ?)",
            (article_ids[2], json.dumps({"Titulo": "Importada sin codigo"})),
        )
        for primary_id, copy_id in (
            (article_ids[0], article_ids[1]),
            (article_ids[1], article_ids[2]),
        ):
            conn.execute(
                "INSERT INTO story_groups(primary_article_id, max_similarity) VALUES (?, 0.95)",
                (primary_id,),
            )
            group_id = int(conn.execute("SELECT last_insert_rowid()").fetchone()[0])
            conn.executemany(
                """
                INSERT INTO story_group_members(group_id, article_id, similarity, is_primary)
                VALUES (?, ?, ?, ?)
                """,
                [
                    (group_id, primary_id, 1.0, 1),
                    (group_id, copy_id, 0.95, 0),
                ],
            )
        conn.commit()
    finally:
        conn.close()

    init_db(db_path)

    with get_conn(db_path) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM schema_migrations WHERE version = 3"
        ).fetchone()[0] == 1
        assert conn.execute(
            "SELECT COUNT(*) FROM schema_migrations WHERE version = 4"
        ).fetchone()[0] == 1
        job_item = conn.execute(
            "SELECT url, url_fingerprint, stage FROM job_items WHERE job_id = 1"
        ).fetchone()
        assert tuple(job_item)[0::2] == ("https://news.example/article", "saved")
        assert len(job_item["url_fingerprint"]) == 64
        assert conn.execute(
            "SELECT article_id FROM imported_rows WHERE row_order = 2"
        ).fetchone()["article_id"] == article_ids[2]
        assert conn.execute(
            "SELECT COUNT(*) FROM story_groups WHERE status = 'possible'"
        ).fetchone()[0] == 1
        assert conn.execute(
            """
            SELECT COUNT(*) FROM (
              SELECT m.article_id
              FROM story_group_members m
              JOIN story_groups g ON g.id = m.group_id AND g.status = 'possible'
              GROUP BY m.article_id HAVING COUNT(*) > 1
            )
            """
        ).fetchone()[0] == 0


def _insert_story(
    conn: sqlite3.Connection,
    *,
    title: str,
    description: str,
    publication_date: str,
    entity: str,
) -> int:
    conn.execute(
        """
        INSERT INTO articles(
          title, description, publication_date, country_origin, status, created_at
        )
        VALUES (?, ?, ?, 'Colombia', 'pending', CURRENT_TIMESTAMP)
        """,
        (title, description, publication_date),
    )
    article_id = int(conn.execute("SELECT last_insert_rowid()").fetchone()[0])
    conn.execute(
        "INSERT INTO entity_details(article_id, entity_type, entity_name) VALUES (?, 'infraestructura', ?)",
        (article_id, entity),
    )
    return article_id


def test_syndicated_variants_group_but_shared_entity_alone_does_not(tmp_path: Path) -> None:
    db_path = tmp_path / "similarity.sqlite3"
    init_db(db_path)
    with get_conn(db_path) as conn:
        original_id = _insert_story(
            conn,
            title="Instalan 500 paneles solares en el puerto de Cartagena",
            description=(
                "La empresa instalo 500 paneles solares sobre los depositos "
                "durante la ampliacion energetica del puerto de Cartagena."
            ),
            publication_date="2026-07-20",
            entity="Panel solar",
        )
        syndicated_id = _insert_story(
            conn,
            title="Instalan 500 paneles solares en el puerto de Cartagena",
            description=(
                "La empresa instaló 500 paneles solares sobre los depósitos "
                "durante la ampliación energética del puerto de Cartagena."
            ),
            publication_date="2026-07-21",
            entity="Panel solar",
        )

        documents = []
        for article_id in (original_id, syndicated_id):
            row = dict(conn.execute("SELECT * FROM articles WHERE id = ?", (article_id,)).fetchone())
            row["entities"] = ["Panel solar"]
            documents.append(row)
        assert story_similarity(*documents) >= SIMILARITY_THRESHOLD

        group_id = group_similar_article(conn, syndicated_id)
        assert group_id is not None
        group = story_group_for_article(conn, original_id)
        assert group is not None
        assert group["id"] == group_id
        assert group["status"] == "possible"
        assert group["member_count"] == 2
        assert group["primary_article_id"] == original_id
        assert {member["id"] for member in group["members"]} == {
            original_id,
            syndicated_id,
        }
        copy = next(member for member in group["members"] if member["id"] == syndicated_id)
        assert copy["similarity"] >= SIMILARITY_THRESHOLD

        unrelated_id = _insert_story(
            conn,
            title="Escuela inaugura una nueva biblioteca infantil",
            description=(
                "El centro educativo amplio sus programas de lectura y tecnologia "
                "para estudiantes jovenes."
            ),
            publication_date="2026-07-21",
            entity="Panel solar",
        )
        unrelated = dict(conn.execute("SELECT * FROM articles WHERE id = ?", (unrelated_id,)).fetchone())
        unrelated["entities"] = ["Panel solar"]
        assert story_similarity(documents[0], unrelated) == 0
        assert group_similar_article(conn, unrelated_id) is None

        assert conn.execute("SELECT COUNT(*) FROM story_groups").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM articles").fetchone()[0] == 3


def test_similarity_rejects_other_countries_or_distant_publication_dates() -> None:
    base = {
        "title": "Instalan 500 paneles solares en el puerto",
        "description": "La empresa completo la obra sobre los depositos.",
        "country_origin": "Colombia",
        "publication_date": "2026-07-20",
        "entities": ["Panel solar"],
    }

    assert story_similarity(base, {**base, "country_origin": "Peru"}) == 0
    assert story_similarity(base, {**base, "publication_date": "2026-08-20"}) == 0


def test_bridge_article_merges_possible_groups_without_overlapping_memberships(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_path = tmp_path / "similarity-bridge.sqlite3"
    init_db(db_path)
    scores = {
        frozenset(("A", "B")): 0.95,
        frozenset(("C", "D")): 0.95,
        frozenset(("B", "E")): 0.96,
        frozenset(("C", "E")): 0.95,
    }

    def fake_similarity(left, right):
        return scores.get(frozenset((left["title"], right["title"])), 0.0)

    monkeypatch.setattr(similarity_module, "story_similarity", fake_similarity)
    with get_conn(db_path) as conn:
        article_ids: dict[str, int] = {}
        for label in "ABCDE":
            conn.execute(
                "INSERT INTO articles(title, status) VALUES (?, 'pending')",
                (label,),
            )
            article_id = int(conn.execute("SELECT last_insert_rowid()").fetchone()[0])
            article_ids[label] = article_id
            group_similar_article(conn, article_id)

        groups = conn.execute(
            "SELECT id, primary_article_id, max_similarity FROM story_groups WHERE status = 'possible'"
        ).fetchall()
        assert len(groups) == 1
        group_id = int(groups[0]["id"])
        members = conn.execute(
            """
            SELECT a.title, m.similarity, m.is_primary
            FROM story_group_members m
            JOIN articles a ON a.id = m.article_id
            WHERE m.group_id = ? ORDER BY a.id
            """,
            (group_id,),
        ).fetchall()
        assert [row["title"] for row in members] == list("ABCDE")
        assert sum(int(row["is_primary"]) for row in members) == 1
        primary = next(row["title"] for row in members if row["is_primary"])
        assert primary == "A"
        assert {
            row["title"]: float(row["similarity"])
            for row in members
        } == {
            label: (1.0 if label == primary else fake_similarity({"title": primary}, {"title": label}))
            for label in "ABCDE"
        }
        overlaps = conn.execute(
            """
            SELECT m.article_id
            FROM story_group_members m
            JOIN story_groups g ON g.id = m.group_id AND g.status = 'possible'
            GROUP BY m.article_id HAVING COUNT(*) > 1
            """
        ).fetchall()
        assert overlaps == []
        conn.execute(
            "INSERT INTO story_groups(primary_article_id) VALUES (?)",
            (article_ids["A"],),
        )
        second_group_id = int(conn.execute("SELECT last_insert_rowid()").fetchone()[0])
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO story_group_members(group_id, article_id, similarity, is_primary)
                VALUES (?, ?, 1, 1)
                """,
                (second_group_id, article_ids["A"]),
            )
