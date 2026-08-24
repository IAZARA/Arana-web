from __future__ import annotations

import sqlite3
from typing import Any

from .db import row_to_dict


ARTICLE_SORTS = {
    "created_at": "a.created_at",
    "publication_date": "COALESCE(a.publication_date, a.created_at)",
    "confidence": "a.confidence",
    "affinity": "COALESCE(a.learning_score, 0.5)",
    "title": "LOWER(a.title)",
    "media": "LOWER(COALESCE(a.media, ''))",
    "country": "LOWER(COALESCE(a.country_origin, ''))",
}


ARTICLE_SUMMARY_SELECT = """
  a.id, a.article_code, a.title, a.publication_date, a.media,
  a.url, a.canonical_url, a.country_origin, a.continent_code, a.language,
  a.category, a.relevance, a.frequency, a.impact, a.keywords, a.location, a.status,
  a.confidence, a.learning_score, a.learning_label, a.learning_reason,
  a.learning_model_version, a.learning_reliability, a.extraction_reason,
  a.validation_reason, a.decision_reason_code, a.reviewer, a.decision_at,
  a.source_id, a.imported_from_excel, a.created_at, a.updated_at,
  (SELECT COUNT(*) FROM entity_details d WHERE d.article_id = a.id) AS detail_count,
  (SELECT GROUP_CONCAT(DISTINCT d.entity_name) FROM entity_details d WHERE d.article_id = a.id) AS entities_csv,
  (
    SELECT g.id FROM story_groups g
    JOIN story_group_members gm ON gm.group_id = g.id
    WHERE gm.article_id = a.id AND g.status IN ('possible', 'confirmed')
    ORDER BY CASE g.status WHEN 'possible' THEN 0 ELSE 1 END, g.id DESC LIMIT 1
  ) AS story_group_id,
  (
    SELECT g.status FROM story_groups g
    JOIN story_group_members gm ON gm.group_id = g.id
    WHERE gm.article_id = a.id AND g.status IN ('possible', 'confirmed')
    ORDER BY CASE g.status WHEN 'possible' THEN 0 ELSE 1 END, g.id DESC LIMIT 1
  ) AS story_group_status,
  (
    SELECT gm.is_primary FROM story_groups g
    JOIN story_group_members gm ON gm.group_id = g.id
    WHERE gm.article_id = a.id AND g.status IN ('possible', 'confirmed')
    ORDER BY CASE g.status WHEN 'possible' THEN 0 ELSE 1 END, g.id DESC LIMIT 1
  ) AS story_group_is_primary,
  (
    SELECT COUNT(*) - 1 FROM story_group_members gm2
    WHERE gm2.group_id = (
      SELECT g.id FROM story_groups g
      JOIN story_group_members gm ON gm.group_id = g.id
      WHERE gm.article_id = a.id AND g.status IN ('possible', 'confirmed')
      ORDER BY CASE g.status WHEN 'possible' THEN 0 ELSE 1 END, g.id DESC LIMIT 1
    )
  ) AS duplicate_count
"""


def query_articles(
    conn: sqlite3.Connection,
    *,
    status: str,
    search: str = "",
    date_from: str | None = None,
    date_to: str | None = None,
    country: str | None = None,
    entity: str | None = None,
    source_id: int | None = None,
    source: str | None = None,
    confidence_min: float | None = None,
    confidence_max: float | None = None,
    affinity_min: float | None = None,
    affinity_max: float | None = None,
    has_duplicates: bool | None = None,
    sort: str = "priority",
    order: str = "desc",
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    where: list[str] = []
    values: list[Any] = []
    if status != "all":
        where.append("a.status = ?")
        values.append(status)
    if search:
        where.append(
            "(a.title LIKE ? OR a.description LIKE ? OR a.keywords LIKE ? OR a.media LIKE ? "
            "OR a.country_origin LIKE ? OR a.location LIKE ? OR EXISTS ("
            "SELECT 1 FROM entity_details d WHERE d.article_id = a.id "
            "AND (d.entity_name LIKE ? OR d.entity_type LIKE ?)))"
        )
        like = f"%{search.strip()}%"
        values.extend([like, like, like, like, like, like, like, like])
    if date_from:
        where.append("DATE(COALESCE(a.publication_date, a.created_at)) >= DATE(?)")
        values.append(date_from)
    if date_to:
        where.append("DATE(COALESCE(a.publication_date, a.created_at)) <= DATE(?)")
        values.append(date_to)
    if country:
        where.append("LOWER(COALESCE(a.country_origin, '')) = LOWER(?)")
        values.append(country.strip())
    if entity:
        where.append(
            "EXISTS (SELECT 1 FROM entity_details d WHERE d.article_id = a.id "
            "AND (LOWER(COALESCE(d.entity_name, '')) LIKE LOWER(?) "
            "OR LOWER(COALESCE(d.entity_type, '')) LIKE LOWER(?)))"
        )
        entity_like = f"%{entity.strip()}%"
        values.extend([entity_like, entity_like])
    if source_id is not None:
        where.append("a.source_id = ?")
        values.append(source_id)
    if source:
        where.append(
            "(LOWER(COALESCE(a.media, '')) LIKE LOWER(?) OR EXISTS (SELECT 1 FROM sources s WHERE s.id = a.source_id AND LOWER(s.name) LIKE LOWER(?)))"
        )
        source_like = f"%{source.strip()}%"
        values.extend([source_like, source_like])
    for column, value, operator in (
        ("a.confidence", confidence_min, ">="),
        ("a.confidence", confidence_max, "<="),
        ("a.learning_score", affinity_min, ">="),
        ("a.learning_score", affinity_max, "<="),
    ):
        if value is not None:
            where.append(f"{column} {operator} ?")
            values.append(value)
    duplicate_exists = """
      EXISTS (
        SELECT 1 FROM story_group_members gm
        JOIN story_groups g ON g.id = gm.group_id
        WHERE gm.article_id = a.id AND g.status = 'possible'
      )
    """
    if has_duplicates is not None:
        where.append(duplicate_exists if has_duplicates else f"NOT ({duplicate_exists})")

    where_clause = f"WHERE {' AND '.join(where)}" if where else ""
    total = int(
        conn.execute(f"SELECT COUNT(*) AS count FROM articles a {where_clause}", values).fetchone()["count"]
    )
    direction = "ASC" if order.lower() == "asc" else "DESC"
    if sort == "priority":
        order_clause = (
            "CASE WHEN a.status = 'pending' THEN COALESCE(a.learning_score, 0.5) ELSE 0 END "
            f"{direction}, a.confidence {direction}, a.created_at {direction}, a.id {direction}"
        )
    else:
        order_clause = f"{ARTICLE_SORTS.get(sort, ARTICLE_SORTS['created_at'])} {direction}, a.id {direction}"
    rows = conn.execute(
        f"""
        SELECT {ARTICLE_SUMMARY_SELECT}
        FROM articles a
        {where_clause}
        ORDER BY {order_clause}
        LIMIT ? OFFSET ?
        """,
        (*values, limit, offset),
    ).fetchall()
    items: list[dict[str, Any]] = []
    for row in rows:
        item = row_to_dict(row) or {}
        item["entities"] = [
            value.strip()
            for value in str(item.pop("entities_csv") or "").split(",")
            if value.strip()
        ]
        item["duplicate_count"] = max(0, int(item.get("duplicate_count") or 0))
        item["has_possible_duplicates"] = (
            item["duplicate_count"] > 0 and item.get("story_group_status") == "possible"
        )
        if item.get("story_group_is_primary") is not None:
            item["story_group_is_primary"] = bool(item["story_group_is_primary"])
        items.append(item)
    return {"items": items, "total": total, "limit": limit, "offset": offset}


def source_metrics(conn: sqlite3.Connection, source_id: int) -> dict[str, Any] | None:
    source = conn.execute("SELECT * FROM sources WHERE id = ?", (source_id,)).fetchone()
    if not source:
        return None
    counters = conn.execute(
        """
        SELECT
          COUNT(*) AS found,
          SUM(CASE WHEN stage <> 'duplicate' THEN 1 ELSE 0 END) AS new,
          SUM(CASE WHEN stage = 'duplicate' THEN 1 ELSE 0 END) AS duplicate,
          SUM(CASE WHEN stage IN ('classified', 'saved') THEN 1 ELSE 0 END) AS relevant,
          SUM(CASE WHEN stage = 'failed' THEN 1 ELSE 0 END) AS failed
        FROM job_items
        WHERE source_id = ?
        """,
        (source_id,),
    ).fetchone()
    result = row_to_dict(source) or {}
    result.update({key: int(counters[key] or 0) for key in ("found", "new", "duplicate", "relevant", "failed")})
    result["last_checked"] = result.get("last_checked_at")
    result["recent_jobs"] = [
        row_to_dict(row)
        for row in conn.execute(
            """
            SELECT j.id, j.status, j.created_at, j.finished_at,
                   COUNT(ji.id) AS found,
                   SUM(CASE WHEN ji.stage = 'saved' THEN 1 ELSE 0 END) AS saved,
                   SUM(CASE WHEN ji.stage = 'failed' THEN 1 ELSE 0 END) AS failed
            FROM jobs j
            JOIN job_items ji ON ji.job_id = j.id AND ji.source_id = ?
            GROUP BY j.id
            ORDER BY j.id DESC
            LIMIT 10
            """,
            (source_id,),
        ).fetchall()
    ]
    return result
