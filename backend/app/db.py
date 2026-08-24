from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Iterable

from .config import settings
from .migrations import apply_migrations


SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS meta (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS jobs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  status TEXT NOT NULL,
  progress INTEGER NOT NULL DEFAULT 0,
  message TEXT,
  errors_json TEXT NOT NULL DEFAULT '[]',
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  finished_at TEXT
);

CREATE TABLE IF NOT EXISTS sources (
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

CREATE TABLE IF NOT EXISTS articles (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  article_code TEXT UNIQUE,
  title TEXT NOT NULL,
  description TEXT,
  body_text TEXT,
  publication_date TEXT,
  media TEXT,
  url TEXT,
  canonical_url TEXT,
  country_origin TEXT,
  continent_code TEXT,
  language TEXT,
  category TEXT,
  relevance TEXT,
  frequency TEXT,
  impact TEXT,
  keywords TEXT,
  location TEXT,
  status TEXT NOT NULL DEFAULT 'pending',
  confidence REAL NOT NULL DEFAULT 0,
  learning_score REAL,
  learning_label TEXT,
  learning_reason TEXT,
  learning_model_version TEXT,
  learning_reliability REAL,
  learning_scored_at TEXT,
  extraction_reason TEXT,
  validation_reason TEXT,
  reviewer TEXT,
  decision_at TEXT,
  source_id INTEGER REFERENCES sources(id),
  imported_from_excel INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_articles_status ON articles(status);
CREATE INDEX IF NOT EXISTS idx_articles_title ON articles(title);
CREATE INDEX IF NOT EXISTS idx_articles_media ON articles(media);
CREATE INDEX IF NOT EXISTS idx_articles_canonical_url ON articles(canonical_url);

CREATE TABLE IF NOT EXISTS decision_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  article_id INTEGER NOT NULL REFERENCES articles(id) ON DELETE CASCADE,
  previous_decision TEXT,
  decision TEXT NOT NULL CHECK(decision IN ('accepted', 'rejected')),
  reviewer TEXT NOT NULL,
  reason TEXT,
  feedback_media TEXT,
  feedback_keywords TEXT,
  source_id INTEGER REFERENCES sources(id) ON DELETE SET NULL,
  source_trust_delta REAL NOT NULL DEFAULT 0,
  effects_active INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_decision_events_article
  ON decision_events(article_id, created_at, id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_decision_events_active_effect
  ON decision_events(article_id) WHERE effects_active = 1;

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

CREATE TABLE IF NOT EXISTS imported_rows (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  row_order INTEGER NOT NULL UNIQUE,
  article_code TEXT,
  article_id INTEGER REFERENCES articles(id) ON DELETE SET NULL,
  row_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS entity_aliases (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  entity_type TEXT NOT NULL,
  alias TEXT NOT NULL,
  canonical TEXT NOT NULL,
  UNIQUE(entity_type, alias)
);

CREATE TABLE IF NOT EXISTS validation_options (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  field TEXT NOT NULL,
  value TEXT NOT NULL,
  UNIQUE(field, value)
);

CREATE TABLE IF NOT EXISTS geo_locations (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  country_full TEXT,
  country_origin TEXT,
  alpha2 TEXT,
  alpha3 TEXT,
  iso_3166_2 TEXT,
  continent TEXT,
  region TEXT,
  geo TEXT,
  UNIQUE(country_origin, alpha2)
);

CREATE TABLE IF NOT EXISTS feedback_stats (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  kind TEXT NOT NULL,
  key TEXT NOT NULL,
  accepted_count INTEGER NOT NULL DEFAULT 0,
  rejected_count INTEGER NOT NULL DEFAULT 0,
  weight REAL NOT NULL DEFAULT 0,
  UNIQUE(kind, key)
);
"""

ARTICLE_OPTIONAL_COLUMNS = {
    "learning_score": "REAL",
    "learning_label": "TEXT",
    "learning_reason": "TEXT",
    "learning_model_version": "TEXT",
    "learning_reliability": "REAL",
    "learning_scored_at": "TEXT",
}


def get_conn(db_path: Path | str | None = None) -> sqlite3.Connection:
    path = Path(db_path or settings.db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 30000")
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        conn.execute("PRAGMA journal_mode = WAL")
    except sqlite3.OperationalError:
        # If another writer is already active, busy_timeout above still lets
        # regular queries wait instead of failing immediately.
        pass
    return conn


def init_db(db_path: Path | str | None = None) -> None:
    with get_conn(db_path) as conn:
        conn.executescript(SCHEMA)
        _ensure_columns(conn, "articles", ARTICLE_OPTIONAL_COLUMNS)
        apply_migrations(conn)
        _normalize_unknown_values(conn)


def _ensure_columns(conn: sqlite3.Connection, table: str, columns: dict[str, str]) -> None:
    existing = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    for name, definition in columns.items():
        if name not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")


def _normalize_unknown_values(conn: sqlite3.Connection) -> None:
    """Represent unknown quantities as NULL instead of a misleading zero."""

    conn.execute(
        "UPDATE entity_details SET quantity = NULL "
        "WHERE quantity IS NOT NULL AND quantity <= 0"
    )
    conn.execute(
        """
        UPDATE entity_details
        SET unit = NULL
        WHERE LOWER(TRIM(COALESCE(unit, ''))) IN (
          'sin dato', 'sin datos', 'sin especificar', 'no especificado', 'no especificada'
        )
        """
    )


def row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {key: row[key] for key in row.keys()}


def json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def json_loads(raw: str | None, default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return default


def upsert_many(
    conn: sqlite3.Connection,
    sql: str,
    rows: Iterable[tuple[Any, ...]],
) -> None:
    conn.executemany(sql, list(rows))
