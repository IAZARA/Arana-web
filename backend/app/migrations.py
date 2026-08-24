from __future__ import annotations

import hashlib
import sqlite3
from collections.abc import Callable


Migration = tuple[int, str, Callable[[sqlite3.Connection], None]]


def _column_names(conn: sqlite3.Connection, table: str) -> set[str]:
    return {str(row["name"]) for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}


def _add_columns(conn: sqlite3.Connection, table: str, columns: dict[str, str]) -> None:
    existing = _column_names(conn, table)
    for name, definition in columns.items():
        if name not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")


def _migration_001_v02_baseline(_: sqlite3.Connection) -> None:
    """Mark the schema that shipped before numbered migrations were introduced."""


def _migration_002_review_queue(conn: sqlite3.Connection) -> None:
    _add_columns(
        conn,
        "jobs",
        {
            "discovered_count": "INTEGER NOT NULL DEFAULT 0",
            "duplicate_count": "INTEGER NOT NULL DEFAULT 0",
            "extracted_count": "INTEGER NOT NULL DEFAULT 0",
            "irrelevant_count": "INTEGER NOT NULL DEFAULT 0",
            "classified_count": "INTEGER NOT NULL DEFAULT 0",
            "saved_count": "INTEGER NOT NULL DEFAULT 0",
            "failed_count": "INTEGER NOT NULL DEFAULT 0",
        },
    )
    _add_columns(conn, "articles", {"decision_reason_code": "TEXT"})
    _add_columns(conn, "decision_events", {"reason_code": "TEXT"})
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS story_groups (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          primary_article_id INTEGER NOT NULL REFERENCES articles(id) ON DELETE CASCADE,
          status TEXT NOT NULL DEFAULT 'possible'
            CHECK(status IN ('possible', 'confirmed', 'dismissed')),
          max_similarity REAL NOT NULL DEFAULT 0,
          confirmed_by TEXT,
          confirmed_at TEXT,
          created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
          updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS story_group_members (
          group_id INTEGER NOT NULL REFERENCES story_groups(id) ON DELETE CASCADE,
          article_id INTEGER NOT NULL REFERENCES articles(id) ON DELETE CASCADE,
          similarity REAL NOT NULL DEFAULT 1,
          is_primary INTEGER NOT NULL DEFAULT 0,
          created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
          PRIMARY KEY(group_id, article_id)
        );

        CREATE INDEX IF NOT EXISTS idx_story_groups_status
          ON story_groups(status, updated_at DESC);
        CREATE INDEX IF NOT EXISTS idx_story_group_members_article
          ON story_group_members(article_id);

        CREATE TABLE IF NOT EXISTS job_items (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
          url TEXT NOT NULL,
          canonical_url TEXT,
          source_id INTEGER REFERENCES sources(id) ON DELETE SET NULL,
          article_id INTEGER REFERENCES articles(id) ON DELETE SET NULL,
          stage TEXT NOT NULL DEFAULT 'discovered',
          error_category TEXT,
          error_message TEXT,
          created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
          updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
          UNIQUE(job_id, url)
        );

        CREATE INDEX IF NOT EXISTS idx_job_items_job_stage
          ON job_items(job_id, stage, id);
        CREATE INDEX IF NOT EXISTS idx_job_items_source
          ON job_items(source_id, created_at DESC);
        """
    )


def _url_fingerprint(value: object) -> str:
    """Return an opaque identity without persisting credentials or query data."""

    raw = str(value or "").strip()
    return hashlib.sha256(raw.encode("utf-8", errors="replace")).hexdigest()


def _rebuild_job_items_with_url_identity(conn: sqlite3.Connection) -> None:
    """Separate a private display URL from the exact URL identity key."""

    if "url_fingerprint" in _column_names(conn, "job_items"):
        rows = conn.execute(
            "SELECT id, url FROM job_items WHERE url_fingerprint IS NULL OR url_fingerprint = ''"
        ).fetchall()
        for row in rows:
            conn.execute(
                "UPDATE job_items SET url_fingerprint = ? WHERE id = ?",
                (_url_fingerprint(row["url"]), row["id"]),
            )
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_job_items_job_fingerprint "
            "ON job_items(job_id, url_fingerprint)"
        )
        return

    conn.execute("DROP INDEX IF EXISTS idx_job_items_job_stage")
    conn.execute("DROP INDEX IF EXISTS idx_job_items_source")
    conn.execute("ALTER TABLE job_items RENAME TO job_items_before_url_identity")
    conn.execute(
        """
        CREATE TABLE job_items (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
          url TEXT NOT NULL,
          url_fingerprint TEXT NOT NULL,
          canonical_url TEXT,
          source_id INTEGER REFERENCES sources(id) ON DELETE SET NULL,
          article_id INTEGER REFERENCES articles(id) ON DELETE SET NULL,
          stage TEXT NOT NULL DEFAULT 'discovered',
          error_category TEXT,
          error_message TEXT,
          created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
          updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
          UNIQUE(job_id, url_fingerprint)
        )
        """
    )
    rows = conn.execute(
        "SELECT * FROM job_items_before_url_identity ORDER BY id"
    ).fetchall()
    for row in rows:
        conn.execute(
            """
            INSERT INTO job_items(
              id, job_id, url, url_fingerprint, canonical_url, source_id, article_id,
              stage, error_category, error_message, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                row["id"],
                row["job_id"],
                row["url"],
                _url_fingerprint(row["url"]),
                row["canonical_url"],
                row["source_id"],
                row["article_id"],
                row["stage"],
                row["error_category"],
                row["error_message"],
                row["created_at"],
                row["updated_at"],
            ),
        )
    conn.execute("DROP TABLE job_items_before_url_identity")
    conn.execute(
        "CREATE INDEX idx_job_items_job_stage ON job_items(job_id, stage, id)"
    )
    conn.execute(
        "CREATE INDEX idx_job_items_source ON job_items(source_id, created_at DESC)"
    )
    conn.execute(
        "CREATE UNIQUE INDEX idx_job_items_job_fingerprint "
        "ON job_items(job_id, url_fingerprint)"
    )


def _merge_overlapping_possible_groups(conn: sqlite3.Connection) -> None:
    """Repair interim v0.3 databases before enforcing one possible group per article."""

    while True:
        overlap = conn.execute(
            """
            SELECT m.article_id, GROUP_CONCAT(g.id) AS group_ids
            FROM story_group_members m
            JOIN story_groups g ON g.id = m.group_id AND g.status = 'possible'
            GROUP BY m.article_id
            HAVING COUNT(DISTINCT g.id) > 1
            ORDER BY m.article_id
            LIMIT 1
            """
        ).fetchone()
        if not overlap:
            break
        group_ids = sorted({int(value) for value in str(overlap["group_ids"]).split(",")})
        winner_id, *loser_ids = group_ids
        winner = conn.execute(
            "SELECT primary_article_id FROM story_groups WHERE id = ?",
            (winner_id,),
        ).fetchone()
        if not winner:
            continue
        primary_id = int(winner["primary_article_id"])
        placeholders = ",".join("?" for _ in group_ids)
        members = conn.execute(
            f"""
            SELECT article_id, MAX(similarity) AS similarity
            FROM story_group_members
            WHERE group_id IN ({placeholders})
            GROUP BY article_id
            """,
            group_ids,
        ).fetchall()
        if loser_ids:
            loser_placeholders = ",".join("?" for _ in loser_ids)
            conn.execute(
                f"DELETE FROM story_groups WHERE id IN ({loser_placeholders})",
                loser_ids,
            )
        for member in members:
            article_id = int(member["article_id"])
            conn.execute(
                """
                INSERT INTO story_group_members(group_id, article_id, similarity, is_primary)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(group_id, article_id) DO UPDATE SET
                  similarity = MAX(story_group_members.similarity, excluded.similarity),
                  is_primary = excluded.is_primary
                """,
                (
                    winner_id,
                    article_id,
                    1.0 if article_id == primary_id else float(member["similarity"] or 0),
                    int(article_id == primary_id),
                ),
            )
        conn.execute(
            """
            UPDATE story_groups
            SET max_similarity = COALESCE((
              SELECT MAX(similarity) FROM story_group_members
              WHERE group_id = ? AND is_primary = 0
            ), 0), updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (winner_id, winner_id),
        )


def _migration_003_integrity_hardening(conn: sqlite3.Connection) -> None:
    _rebuild_job_items_with_url_identity(conn)
    _merge_overlapping_possible_groups(conn)
    # Imported lazily so db.py can finish defining its helpers before the
    # similarity module imports them during init_db().
    from .story_similarity import normalize_group_similarities

    possible_groups = conn.execute(
        "SELECT id FROM story_groups WHERE status = 'possible' ORDER BY id"
    ).fetchall()
    for group in possible_groups:
        normalize_group_similarities(conn, int(group["id"]))
    conn.execute("DROP TRIGGER IF EXISTS trg_story_member_single_possible")
    conn.execute(
        """
        CREATE TRIGGER trg_story_member_single_possible
        BEFORE INSERT ON story_group_members
        WHEN (SELECT status FROM story_groups WHERE id = NEW.group_id) = 'possible'
          AND EXISTS (
            SELECT 1
            FROM story_group_members existing
            JOIN story_groups existing_group ON existing_group.id = existing.group_id
            WHERE existing.article_id = NEW.article_id
              AND existing.group_id <> NEW.group_id
              AND existing_group.status = 'possible'
          )
        BEGIN
          SELECT RAISE(ABORT, 'article already belongs to a possible story group');
        END
        """
    )
    conn.execute("DROP TRIGGER IF EXISTS trg_story_member_single_possible_update")
    conn.execute(
        """
        CREATE TRIGGER trg_story_member_single_possible_update
        BEFORE UPDATE OF group_id, article_id ON story_group_members
        WHEN (SELECT status FROM story_groups WHERE id = NEW.group_id) = 'possible'
          AND EXISTS (
            SELECT 1
            FROM story_group_members existing
            JOIN story_groups existing_group ON existing_group.id = existing.group_id
            WHERE existing.article_id = NEW.article_id
              AND existing_group.status = 'possible'
              AND NOT (
                existing.group_id = OLD.group_id
                AND existing.article_id = OLD.article_id
              )
          )
        BEGIN
          SELECT RAISE(ABORT, 'article already belongs to a possible story group');
        END
        """
    )
    conn.execute("DROP TRIGGER IF EXISTS trg_story_group_single_possible_status")
    conn.execute(
        """
        CREATE TRIGGER trg_story_group_single_possible_status
        BEFORE UPDATE OF status ON story_groups
        WHEN NEW.status = 'possible' AND OLD.status <> 'possible'
          AND EXISTS (
            SELECT 1
            FROM story_group_members candidate
            JOIN story_group_members existing ON existing.article_id = candidate.article_id
            JOIN story_groups existing_group ON existing_group.id = existing.group_id
            WHERE candidate.group_id = NEW.id
              AND existing.group_id <> NEW.id
              AND existing_group.status = 'possible'
          )
        BEGIN
          SELECT RAISE(ABORT, 'article already belongs to a possible story group');
        END
        """
    )


def _migration_004_generic_entities(conn: sqlite3.Connection) -> None:
    """Install the public, topic-neutral article and entity contract."""

    _add_columns(conn, "articles", {"location": "TEXT"})
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS entity_details (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          article_id INTEGER NOT NULL REFERENCES articles(id) ON DELETE CASCADE,
          entity_type TEXT,
          entity_name TEXT,
          quantity REAL,
          unit TEXT,
          actor TEXT,
          location TEXT,
          region TEXT,
          sub_region TEXT,
          country TEXT,
          province TEXT,
          district TEXT,
          alpha2 TEXT,
          iso_3166_2 TEXT,
          geo_country TEXT,
          geo_province TEXT,
          geo_district TEXT,
          created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );

        CREATE INDEX IF NOT EXISTS idx_entity_details_article
          ON entity_details(article_id, id);
        CREATE INDEX IF NOT EXISTS idx_entity_details_name
          ON entity_details(entity_name);

        CREATE TABLE IF NOT EXISTS entity_aliases (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          entity_type TEXT NOT NULL,
          alias TEXT NOT NULL,
          canonical TEXT NOT NULL,
          UNIQUE(entity_type, alias)
        );

        CREATE TABLE IF NOT EXISTS imported_rows (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          row_order INTEGER NOT NULL UNIQUE,
          article_code TEXT,
          article_id INTEGER REFERENCES articles(id) ON DELETE SET NULL,
          row_json TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_imported_rows_article
          ON imported_rows(article_id);
        """
    )


MIGRATIONS: tuple[Migration, ...] = (
    (1, "initial schema", _migration_001_v02_baseline),
    (2, "review queue", _migration_002_review_queue),
    (3, "integrity hardening", _migration_003_integrity_hardening),
    (4, "generic entity model", _migration_004_generic_entities),
)


def apply_migrations(conn: sqlite3.Connection) -> list[int]:
    """Apply every pending migration in order and return applied versions."""

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
          version INTEGER PRIMARY KEY,
          name TEXT NOT NULL,
          applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    applied = {
        int(row["version"])
        for row in conn.execute("SELECT version FROM schema_migrations").fetchall()
    }
    newly_applied: list[int] = []
    for version, name, migrate in MIGRATIONS:
        if version in applied:
            continue
        with conn:
            if not conn.in_transaction:
                conn.execute("BEGIN IMMEDIATE")
            migrate(conn)
            conn.execute(
                "INSERT INTO schema_migrations(version, name) VALUES (?, ?)",
                (version, name),
            )
        newly_applied.append(version)
    return newly_applied
