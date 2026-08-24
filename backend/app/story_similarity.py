from __future__ import annotations

from collections import Counter
from datetime import date, datetime
import math
import re
import sqlite3
from typing import Any

from .db import row_to_dict
from .rules import normalize_text


SIMILARITY_THRESHOLD = 0.90
MAX_DATE_DISTANCE_DAYS = 7
MIN_TITLE_SIMILARITY = 0.82

_TOKEN_RE = re.compile(r"[a-z0-9]{2,}")
_STOPWORDS = {
    "a", "al", "ante", "como", "con", "contra", "de", "del", "desde", "durante",
    "el", "ella", "en", "entre", "era", "es", "esta", "este", "fue", "ha", "la",
    "las", "lo", "los", "mas", "para", "por", "que", "se", "sin", "sobre", "su",
    "sus", "tras", "un", "una", "y", "the", "of", "in", "to", "and", "for", "on",
    "da", "das", "do", "dos", "e", "em", "no", "na", "nas", "nos", "um", "uma",
}


def _tokens(value: str | None) -> list[str]:
    return [
        token
        for token in _TOKEN_RE.findall(normalize_text(value))
        if token not in _STOPWORDS
    ]


def _counter(value: str | None) -> Counter[str]:
    return Counter(_tokens(value))


def _article_counter(article: dict[str, Any]) -> Counter[str]:
    counts: Counter[str] = Counter()
    for field, weight in (("title", 4), ("description", 2), ("country_origin", 2)):
        for token in _tokens(str(article.get(field) or "")):
            counts[token] += weight
    for entity in article.get("entities") or []:
        for token in _tokens(str(entity)):
            counts[token] += 3
    return counts


def _tfidf_vectors(counters: list[Counter[str]]) -> list[dict[str, float]]:
    if not counters:
        return []
    document_frequency: Counter[str] = Counter()
    for counts in counters:
        document_frequency.update(counts.keys())
    document_count = len(counters)
    idf = {
        token: math.log((1 + document_count) / (1 + frequency)) + 1.0
        for token, frequency in document_frequency.items()
    }
    return [
        {token: (1.0 + math.log(count)) * idf[token] for token, count in counts.items() if count > 0}
        for counts in counters
    ]


def _cosine(left: dict[str, float], right: dict[str, float]) -> float:
    if not left or not right:
        return 0.0
    shared = left.keys() & right.keys()
    numerator = sum(left[token] * right[token] for token in shared)
    left_norm = math.sqrt(sum(value * value for value in left.values()))
    right_norm = math.sqrt(sum(value * value for value in right.values()))
    if not left_norm or not right_norm:
        return 0.0
    return numerator / (left_norm * right_norm)


def _parse_date(value: Any) -> date | None:
    if not value:
        return None
    raw = str(value).strip()[:10]
    try:
        return date.fromisoformat(raw)
    except ValueError:
        try:
            return datetime.fromisoformat(str(value).replace("Z", "+00:00")).date()
        except ValueError:
            return None


def story_similarity(left: dict[str, Any], right: dict[str, Any]) -> float:
    """Return a conservative TF-IDF similarity score for two classified articles."""

    left_country = normalize_text(str(left.get("country_origin") or ""))
    right_country = normalize_text(str(right.get("country_origin") or ""))
    if left_country and right_country and left_country != right_country:
        return 0.0

    left_date = _parse_date(left.get("publication_date") or left.get("created_at"))
    right_date = _parse_date(right.get("publication_date") or right.get("created_at"))
    days_apart: int | None = None
    if left_date and right_date:
        days_apart = abs((left_date - right_date).days)
        if days_apart > MAX_DATE_DISTANCE_DAYS:
            return 0.0

    left_entities = {normalize_text(str(value)) for value in left.get("entities") or [] if value}
    right_entities = {normalize_text(str(value)) for value in right.get("entities") or [] if value}

    title_vectors = _tfidf_vectors([_counter(left.get("title")), _counter(right.get("title"))])
    title_similarity = _cosine(title_vectors[0], title_vectors[1])
    if title_similarity < MIN_TITLE_SIMILARITY:
        # Sharing only one entity is deliberately insufficient to form a group.
        return 0.0

    content_vectors = _tfidf_vectors([_article_counter(left), _article_counter(right)])
    content_similarity = _cosine(content_vectors[0], content_vectors[1])
    entity_similarity = (
        len(left_entities & right_entities) / len(left_entities | right_entities)
        if left_entities and right_entities
        else 0.5
    )
    temporal_similarity = 0.5 if days_apart is None else max(0.0, 1.0 - days_apart / (MAX_DATE_DISTANCE_DAYS + 1))
    score = (
        content_similarity * 0.75
        + title_similarity * 0.20
        + entity_similarity * 0.03
        + temporal_similarity * 0.02
    )
    return round(max(0.0, min(1.0, score)), 4)


def _article_documents(conn: sqlite3.Connection, article_id: int) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    rows = conn.execute(
        """
        SELECT a.*,
          GROUP_CONCAT(DISTINCT d.entity_name) AS entity_names
        FROM articles a
        LEFT JOIN entity_details d ON d.article_id = a.id
        WHERE a.id = ? OR (
          a.id <> ?
          AND a.status <> 'historic'
          AND a.created_at >= datetime('now', '-30 days')
        )
        GROUP BY a.id
        ORDER BY a.id DESC
        LIMIT 501
        """,
        (article_id, article_id),
    ).fetchall()
    documents: list[dict[str, Any]] = []
    target: dict[str, Any] | None = None
    for row in rows:
        item = row_to_dict(row) or {}
        item["entities"] = [value.strip() for value in str(item.pop("entity_names") or "").split(",") if value.strip()]
        documents.append(item)
        if int(item["id"]) == article_id:
            target = item
    return target, documents


def _documents_for_ids(
    conn: sqlite3.Connection,
    article_ids: set[int],
) -> dict[int, dict[str, Any]]:
    if not article_ids:
        return {}
    placeholders = ",".join("?" for _ in article_ids)
    rows = conn.execute(
        f"""
        SELECT a.*, GROUP_CONCAT(DISTINCT d.entity_name) AS entity_names
        FROM articles a
        LEFT JOIN entity_details d ON d.article_id = a.id
        WHERE a.id IN ({placeholders})
        GROUP BY a.id
        """,
        sorted(article_ids),
    ).fetchall()
    documents: dict[int, dict[str, Any]] = {}
    for row in rows:
        item = row_to_dict(row) or {}
        item["entities"] = [
            value.strip()
            for value in str(item.pop("entity_names") or "").split(",")
            if value.strip()
        ]
        documents[int(item["id"])] = item
    return documents


def _possible_group_component(
    conn: sqlite3.Connection,
    article_ids: set[int],
) -> tuple[set[int], set[int]]:
    """Return every possible group connected to the seed articles and its members."""

    group_ids: set[int] = set()
    member_ids = set(article_ids)
    while member_ids:
        article_placeholders = ",".join("?" for _ in member_ids)
        rows = conn.execute(
            f"""
            SELECT DISTINCT g.id
            FROM story_groups g
            JOIN story_group_members m ON m.group_id = g.id
            WHERE g.status = 'possible' AND m.article_id IN ({article_placeholders})
            """,
            sorted(member_ids),
        ).fetchall()
        discovered_groups = {int(row["id"]) for row in rows}
        new_groups = discovered_groups - group_ids
        if not new_groups:
            break
        group_ids.update(new_groups)
        group_placeholders = ",".join("?" for _ in new_groups)
        rows = conn.execute(
            f"SELECT article_id FROM story_group_members WHERE group_id IN ({group_placeholders})",
            sorted(new_groups),
        ).fetchall()
        member_ids.update(int(row["article_id"]) for row in rows)
    return group_ids, member_ids


def _primary_sort_key(article: dict[str, Any]) -> tuple[bool, date, int]:
    published = _parse_date(article.get("publication_date") or article.get("created_at"))
    return (published is None, published or date.max, int(article["id"]))


def normalize_group_similarities(conn: sqlite3.Connection, group_id: int) -> None:
    """Make every stored score relative to the group's declared primary article."""

    group = conn.execute(
        "SELECT primary_article_id FROM story_groups WHERE id = ?",
        (group_id,),
    ).fetchone()
    if not group:
        return
    member_ids = {
        int(row["article_id"])
        for row in conn.execute(
            "SELECT article_id FROM story_group_members WHERE group_id = ?",
            (group_id,),
        ).fetchall()
    }
    documents = _documents_for_ids(conn, member_ids)
    if not documents:
        return
    primary_id = int(group["primary_article_id"])
    if primary_id not in documents:
        primary_id = int(min(documents.values(), key=_primary_sort_key)["id"])
    primary = documents[primary_id]
    similarities: list[float] = []
    for member_id, member in documents.items():
        similarity = 1.0 if member_id == primary_id else story_similarity(primary, member)
        if member_id != primary_id:
            similarities.append(similarity)
        conn.execute(
            """
            UPDATE story_group_members
            SET similarity = ?, is_primary = ?
            WHERE group_id = ? AND article_id = ?
            """,
            (similarity, int(member_id == primary_id), group_id, member_id),
        )
    conn.execute(
        """
        UPDATE story_groups
        SET primary_article_id = ?, max_similarity = ?, updated_at = CURRENT_TIMESTAMP
        WHERE id = ?
        """,
        (primary_id, max(similarities, default=0.0), group_id),
    )


def group_similar_article(
    conn: sqlite3.Connection,
    article_id: int,
    *,
    threshold: float = SIMILARITY_THRESHOLD,
) -> int | None:
    """Attach a new article to a possible group; originals are never removed."""

    target, documents = _article_documents(conn, article_id)
    if target is None:
        return None
    matches = [
        (item, story_similarity(target, item))
        for item in documents
        if int(item["id"]) != article_id
    ]
    matches = [(item, score) for item, score in matches if score >= threshold]
    if not matches:
        return None
    direct_member_ids = {article_id, *(int(item["id"]) for item, _ in matches)}
    group_ids, connected_member_ids = _possible_group_component(conn, direct_member_ids)
    member_ids = direct_member_ids | connected_member_ids
    member_documents = _documents_for_ids(conn, member_ids)
    if len(member_documents) < 2:
        return None

    primary = min(member_documents.values(), key=_primary_sort_key)
    primary_id = int(primary["id"])
    if group_ids:
        group_id = min(group_ids)
        loser_ids = sorted(group_ids - {group_id})
        if loser_ids:
            placeholders = ",".join("?" for _ in loser_ids)
            conn.execute(
                f"DELETE FROM story_groups WHERE id IN ({placeholders})",
                loser_ids,
            )
        conn.execute(
            "UPDATE story_groups SET primary_article_id = ? WHERE id = ?",
            (primary_id, group_id),
        )
    else:
        conn.execute(
            "INSERT INTO story_groups(primary_article_id, max_similarity) VALUES (?, 0)",
            (primary_id,),
        )
        group_id = int(conn.execute("SELECT last_insert_rowid()").fetchone()[0])

    # Similarity is always stored relative to the primary shown to the user.
    # Connected groups may contain transitive matches, so their displayed score
    # can legitimately be below the edge threshold that joined the components.
    conn.execute("DELETE FROM story_group_members WHERE group_id = ?", (group_id,))
    similarities: list[float] = []
    for member_id in sorted(member_documents):
        member = member_documents[member_id]
        similarity = 1.0 if member_id == primary_id else story_similarity(primary, member)
        if member_id != primary_id:
            similarities.append(similarity)
        conn.execute(
            """
            INSERT INTO story_group_members(group_id, article_id, similarity, is_primary)
            VALUES (?, ?, ?, ?)
            """,
            (group_id, member_id, similarity, int(member_id == primary_id)),
        )
    conn.execute(
        """
        UPDATE story_groups
        SET primary_article_id = ?, max_similarity = ?, updated_at = CURRENT_TIMESTAMP
        WHERE id = ?
        """,
        (primary_id, max(similarities, default=0.0), group_id),
    )
    return group_id


def story_group_for_article(conn: sqlite3.Connection, article_id: int) -> dict[str, Any] | None:
    group = conn.execute(
        """
        SELECT g.*
        FROM story_groups g
        JOIN story_group_members m ON m.group_id = g.id
        WHERE m.article_id = ?
        ORDER BY CASE g.status WHEN 'possible' THEN 0 WHEN 'confirmed' THEN 1 ELSE 2 END, g.id DESC
        LIMIT 1
        """,
        (article_id,),
    ).fetchone()
    if not group:
        return None
    return story_group_by_id(conn, int(group["id"]))


def story_group_by_id(conn: sqlite3.Connection, group_id: int) -> dict[str, Any] | None:
    group = conn.execute("SELECT * FROM story_groups WHERE id = ?", (group_id,)).fetchone()
    if not group:
        return None
    data = row_to_dict(group) or {}
    members = conn.execute(
        """
        SELECT a.id, a.article_code, a.title, a.media, a.publication_date, a.status,
               a.country_origin, a.url, a.canonical_url, m.similarity, m.is_primary
        FROM story_group_members m
        JOIN articles a ON a.id = m.article_id
        WHERE m.group_id = ?
        ORDER BY m.is_primary DESC, m.similarity DESC, a.id
        """,
        (group_id,),
    ).fetchall()
    data["members"] = [row_to_dict(member) for member in members]
    data["member_count"] = len(members)
    return data
