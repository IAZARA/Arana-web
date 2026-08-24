from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Any

from .db import get_conn, json_dumps, json_loads
from .ai_classifier import classify_article
from .diagnostics import (
    diagnose_exception,
    redact_sensitive_text,
    safe_url_for_storage,
    url_fingerprint,
)
from .local_learning import apply_learning_score
from .rules import clean_queries, next_article_code
from .scraper import (
    Candidate,
    ExtractedArticle,
    discover_candidates,
    discover_google_news_candidates,
    discover_news_search_candidates,
    extract_many,  # Kept as a public compatibility import for existing callers/tests.
    extract_many_with_outcomes,
)
from .story_similarity import group_similar_article


JOB_COUNTER_COLUMNS = (
    "discovered_count",
    "duplicate_count",
    "extracted_count",
    "irrelevant_count",
    "classified_count",
    "saved_count",
    "failed_count",
)


@dataclass
class UpdateRequest:
    urls: list[str]
    queries: list[str]
    limit_per_source: int = 6


def create_job(conn: sqlite3.Connection) -> int:
    conn.execute("INSERT INTO jobs(status, progress, message) VALUES ('queued', 0, 'En cola')")
    job_id = int(conn.execute("SELECT last_insert_rowid()").fetchone()[0])
    conn.commit()
    return job_id


def set_job(
    conn: sqlite3.Connection,
    job_id: int,
    status: str | None = None,
    progress: int | None = None,
    message: str | None = None,
    error: str | None = None,
    finished: bool = False,
) -> None:
    row = conn.execute("SELECT errors_json FROM jobs WHERE id = ?", (job_id,)).fetchone()
    errors = json_loads(row["errors_json"] if row else "[]", [])
    if error:
        errors.append(redact_sensitive_text(error))
    updates: dict[str, Any] = {"errors_json": json_dumps(errors)}
    if status is not None:
        updates["status"] = status
    if progress is not None:
        updates["progress"] = progress
    if message is not None:
        updates["message"] = message
    if finished:
        updates["finished_at"] = "__CURRENT_TIMESTAMP__"

    set_fragments = []
    values = []
    for key, value in updates.items():
        if value == "__CURRENT_TIMESTAMP__":
            set_fragments.append(f"{key} = CURRENT_TIMESTAMP")
        else:
            set_fragments.append(f"{key} = ?")
            values.append(value)
    conn.execute(f"UPDATE jobs SET {', '.join(set_fragments)} WHERE id = ?", (*values, job_id))
    conn.commit()


def run_update(job_id: int, payload: dict[str, Any], db_path: str | None = None) -> None:
    with get_conn(db_path) as conn:
        counters = _empty_job_counters()
        queries = clean_queries(payload.get("queries") or [])
        try:
            set_job(conn, job_id, "running", 5, "Buscando contenidos")
            _write_job_counters(conn, job_id, counters)
            conn.commit()

            candidates = _unique_candidates(_collect_candidates(conn, payload))
            counters["discovered_count"] = len(candidates)
            for candidate in candidates:
                _record_discovered_item(conn, job_id, candidate)
            _write_job_counters(conn, job_id, counters)
            conn.commit()
            if not candidates:
                set_job(
                    conn,
                    job_id,
                    "completed",
                    100,
                    "No se encontraron contenidos nuevos. Agrega consultas, sitios, fuentes RSS o enlaces puntuales.",
                    finished=True,
                )
                return

            fresh_candidates: list[Candidate] = []
            for candidate in candidates:
                # URL-only filtering is intentional here: same-title syndications
                # must survive so the approximate story grouper can compare them.
                if _candidate_exists(conn, candidate, url_only=True):
                    counters["duplicate_count"] += 1
                    _update_job_item(conn, job_id, candidate.url, stage="duplicate")
                else:
                    fresh_candidates.append(candidate)
            _write_job_counters(conn, job_id, counters)
            conn.commit()

            skipped_count = counters["duplicate_count"]
            if not fresh_candidates:
                set_job(
                    conn,
                    job_id,
                    "completed",
                    100,
                    f"No hay novedades: {skipped_count} enlaces ya estaban en la base.",
                    finished=True,
                )
                return

            set_job(
                conn,
                job_id,
                progress=25,
                message=f"{len(fresh_candidates)} candidatas nuevas; {skipped_count} duplicadas descartadas antes de extraer",
            )

            max_articles = max(1, int(payload.get("max_articles") or 35))
            outcomes = extract_many_with_outcomes(
                fresh_candidates,
                limit=max_articles,
                queries=queries,
            )
            extracted: list[tuple[Candidate, ExtractedArticle]] = []
            for outcome in outcomes:
                article = outcome.article
                canonical_url = article.canonical_url if article else None
                if outcome.stage == "failed":
                    counters["failed_count"] += 1
                    _update_job_item(
                        conn,
                        job_id,
                        outcome.candidate.url,
                        stage="failed",
                        canonical_url=canonical_url,
                        error_category=outcome.error_category or "crawler",
                        error_message=outcome.error_message or "El extractor no pudo procesar la página.",
                    )
                elif outcome.stage == "irrelevant":
                    counters["irrelevant_count"] += 1
                    _update_job_item(
                        conn,
                        job_id,
                        outcome.candidate.url,
                        stage="irrelevant",
                        canonical_url=canonical_url,
                    )
                elif outcome.stage == "extracted" and article is not None:
                    counters["extracted_count"] += 1
                    _update_job_item(
                        conn,
                        job_id,
                        outcome.candidate.url,
                        stage="extracted",
                        canonical_url=canonical_url,
                    )
                    extracted.append((outcome.candidate, article))
                else:
                    diagnostic = diagnose_exception(
                        ValueError(f"Resultado de extracción no válido: {outcome.stage}"),
                        stage="validation",
                    )
                    counters["failed_count"] += 1
                    _update_job_item(
                        conn,
                        job_id,
                        outcome.candidate.url,
                        stage="failed",
                        canonical_url=canonical_url,
                        error_category=diagnostic.category,
                        error_message=diagnostic.message,
                    )
            _write_job_counters(conn, job_id, counters)
            conn.commit()

            selected = extracted[:max_articles]
            total = max(len(selected), 1)
            for index, (candidate, article) in enumerate(selected, start=1):
                if _exists(conn, article.canonical_url, article.title):
                    counters["duplicate_count"] += 1
                    _update_job_item(
                        conn,
                        job_id,
                        candidate.url,
                        stage="duplicate",
                        canonical_url=article.canonical_url,
                    )
                    _write_job_counters(conn, job_id, counters)
                    conn.commit()
                    _update_analysis_progress(conn, job_id, index, total)
                    continue

                try:
                    classification = classify_article(conn, article, queries=queries)
                except Exception as exc:  # noqa: BLE001 - isolate classification by URL.
                    conn.rollback()
                    diagnostic = diagnose_exception(exc, stage="ai")
                    counters["failed_count"] += 1
                    _update_job_item(
                        conn,
                        job_id,
                        candidate.url,
                        stage="failed",
                        canonical_url=article.canonical_url,
                        error_category=diagnostic.category,
                        error_message=diagnostic.message,
                    )
                    _write_job_counters(conn, job_id, counters)
                    conn.commit()
                    _update_analysis_progress(conn, job_id, index, total)
                    continue

                try:
                    classification = apply_learning_score(conn, article, classification)
                except Exception as exc:  # noqa: BLE001 - local scoring is isolated by URL too.
                    conn.rollback()
                    diagnostic = diagnose_exception(exc, stage="validation")
                    counters["failed_count"] += 1
                    _update_job_item(
                        conn,
                        job_id,
                        candidate.url,
                        stage="failed",
                        canonical_url=article.canonical_url,
                        error_category=diagnostic.category,
                        error_message=diagnostic.message,
                    )
                    _write_job_counters(conn, job_id, counters)
                    conn.commit()
                    _update_analysis_progress(conn, job_id, index, total)
                    continue

                warning = classification.get("classification_warning") or {}
                warning_category = str(warning.get("category") or "ai") if warning else None
                warning_message = str(warning.get("message") or "") if warning else None
                counters["classified_count"] += 1
                _update_job_item(
                    conn,
                    job_id,
                    candidate.url,
                    stage="classified",
                    canonical_url=article.canonical_url,
                    error_category=warning_category,
                    error_message=warning_message,
                )
                _write_job_counters(conn, job_id, counters)
                conn.commit()

                try:
                    article_id = _insert_pending_article(conn, article, classification)
                    group_similar_article(conn, article_id)
                    _update_job_item(
                        conn,
                        job_id,
                        candidate.url,
                        stage="saved",
                        canonical_url=article.canonical_url,
                        article_id=article_id,
                        error_category=warning_category,
                        error_message=warning_message,
                    )
                    counters["saved_count"] += 1
                    _write_job_counters(conn, job_id, counters)
                    conn.commit()
                except Exception as exc:  # noqa: BLE001 - one invalid article must not stop the job.
                    conn.rollback()
                    diagnostic = diagnose_exception(exc, stage="validation")
                    counters["failed_count"] += 1
                    _update_job_item(
                        conn,
                        job_id,
                        candidate.url,
                        stage="failed",
                        canonical_url=article.canonical_url,
                        error_category=diagnostic.category,
                        error_message=diagnostic.message,
                    )
                    _write_job_counters(conn, job_id, counters)
                    conn.commit()

                _update_analysis_progress(conn, job_id, index, total)

            set_job(
                conn,
                job_id,
                "completed",
                100,
                (
                    f"Actualizacion lista: {counters['saved_count']} contenidos nuevos, "
                    f"{counters['duplicate_count']} duplicadas, "
                    f"{counters['irrelevant_count']} irrelevantes y "
                    f"{counters['failed_count']} fallidas."
                ),
                finished=True,
            )
        except Exception as exc:  # noqa: BLE001 - surfaced in job details for the UI.
            conn.rollback()
            diagnostic = diagnose_exception(exc, stage="validation")
            set_job(
                conn,
                job_id,
                "failed",
                100,
                "La actualizacion fallo",
                error=diagnostic.message,
                finished=True,
            )


def _empty_job_counters() -> dict[str, int]:
    return {column: 0 for column in JOB_COUNTER_COLUMNS}


def _write_job_counters(
    conn: sqlite3.Connection,
    job_id: int,
    counters: dict[str, int],
) -> None:
    assignments = ", ".join(f"{column} = ?" for column in JOB_COUNTER_COLUMNS)
    values = [max(0, int(counters.get(column, 0))) for column in JOB_COUNTER_COLUMNS]
    conn.execute(f"UPDATE jobs SET {assignments} WHERE id = ?", (*values, job_id))


def _unique_candidates(candidates: list[Candidate]) -> list[Candidate]:
    unique: list[Candidate] = []
    seen: set[str] = set()
    for candidate in candidates:
        raw_url = str(candidate.url or "").strip()
        url_key = url_fingerprint(raw_url) if raw_url else ""
        if not raw_url or url_key in seen:
            continue
        seen.add(url_key)
        unique.append(candidate)
    return unique


def _record_discovered_item(
    conn: sqlite3.Connection,
    job_id: int,
    candidate: Candidate,
) -> None:
    conn.execute(
        """
        INSERT INTO job_items(job_id, url, url_fingerprint, source_id, stage)
        VALUES (?, ?, ?, ?, 'discovered')
        ON CONFLICT(job_id, url_fingerprint) DO UPDATE SET
          url = excluded.url,
          canonical_url = NULL,
          source_id = excluded.source_id,
          article_id = NULL,
          stage = 'discovered',
          error_category = NULL,
          error_message = NULL,
          updated_at = CURRENT_TIMESTAMP
        """,
        (
            job_id,
            safe_url_for_storage(candidate.url),
            url_fingerprint(candidate.url),
            candidate.source_id,
        ),
    )


def _update_job_item(
    conn: sqlite3.Connection,
    job_id: int,
    url: str,
    *,
    stage: str,
    canonical_url: str | None = None,
    article_id: int | None = None,
    error_category: str | None = None,
    error_message: str | None = None,
) -> None:
    conn.execute(
        """
        UPDATE job_items
        SET stage = ?,
            canonical_url = COALESCE(?, canonical_url),
            article_id = COALESCE(?, article_id),
            error_category = ?,
            error_message = ?,
            updated_at = CURRENT_TIMESTAMP
        WHERE job_id = ? AND url_fingerprint = ?
        """,
        (
            stage,
            safe_url_for_storage(canonical_url) if canonical_url else None,
            article_id,
            error_category,
            redact_sensitive_text(error_message) if error_message else None,
            job_id,
            url_fingerprint(url),
        ),
    )


def _update_analysis_progress(
    conn: sqlite3.Connection,
    job_id: int,
    index: int,
    total: int,
) -> None:
    progress = 25 + int(index / max(total, 1) * 65)
    set_job(conn, job_id, progress=progress, message=f"Analizados {index}/{total} contenidos")


def _collect_candidates(conn: sqlite3.Connection, payload: dict[str, Any]) -> list[Candidate]:
    candidates: list[Candidate] = []
    limit_per_source = int(payload.get("limit_per_source") or 6)
    max_articles = int(payload.get("max_articles") or 35)
    queries = clean_queries(payload.get("queries") or [])

    # Explicit URLs have priority and are allowed through the thematic filter;
    # extraction still applies URL safety and empty-content validation.
    for raw_url in payload.get("urls") or []:
        url = str(raw_url).strip()
        if url:
            candidates.append(Candidate(url=url, is_manual=True))

    if queries and payload.get("use_news_search", True):
        candidates.extend(
            discover_google_news_candidates(queries=queries, limit=max(20, max_articles))
        )
        candidates.extend(
            discover_news_search_candidates(
                queries=queries,
                limit=max(20, max_articles),
                timespan=str(payload.get("timespan") or "7d"),
            )
        )

    if queries:
        rows = conn.execute(
            "SELECT id, name, url FROM sources WHERE enabled = 1 ORDER BY trust_score DESC, accepted_count DESC LIMIT 12"
        ).fetchall()
        for row in rows:
            candidates.extend(
                discover_candidates(
                    row["url"],
                    row["id"],
                    row["name"],
                    limit_per_source,
                    queries=queries,
                )
            )
            conn.execute("UPDATE sources SET last_checked_at = CURRENT_TIMESTAMP WHERE id = ?", (row["id"],))

    seen: set[str] = set()
    unique: list[Candidate] = []
    for candidate in candidates:
        if candidate.url in seen:
            continue
        seen.add(candidate.url)
        unique.append(candidate)
    return unique[:120]


def _exists(
    conn: sqlite3.Connection,
    canonical_url: str,
    title: str | None = None,
) -> bool:
    """Return whether a canonical URL is already stored.

    ``title`` stays in the signature for callers from v0.2, but title equality is
    deliberately not a duplicate signal anymore.
    """

    row = conn.execute(
        """
        SELECT id FROM articles
        WHERE canonical_url = ?
        LIMIT 1
        """,
        (canonical_url,),
    ).fetchone()
    return row is not None


def _candidate_exists(
    conn: sqlite3.Connection,
    candidate: Candidate,
    *,
    url_only: bool = False,
) -> bool:
    if url_only:
        row = conn.execute(
            """
            SELECT id
            FROM articles
            WHERE canonical_url = ? OR url = ?
            LIMIT 1
            """,
            (candidate.url, candidate.url),
        ).fetchone()
        return row is not None

    title = str(candidate.title or "").strip()
    row = conn.execute(
        """
        SELECT id
        FROM articles
        WHERE canonical_url = ?
           OR url = ?
           OR (? <> '' AND LOWER(TRIM(title)) = LOWER(?))
        LIMIT 1
        """,
        (candidate.url, candidate.url, title, title),
    ).fetchone()
    return row is not None


def _insert_pending_article(conn: sqlite3.Connection, extracted, classification: dict[str, Any]) -> int:
    article_data = classification["article"]
    learning = classification.get("learning") or {}
    article_code = next_article_code(conn)
    conn.execute(
        """
        INSERT INTO articles(
          article_code, title, description, body_text, publication_date, media, url, canonical_url,
          country_origin, continent_code, language, category, relevance, frequency, impact,
          keywords, location, status, confidence, learning_score, learning_label, learning_reason,
          learning_model_version, learning_reliability, learning_scored_at, extraction_reason, source_id
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP, ?, ?)
        """,
        (
            article_code,
            article_data.get("title") or extracted.title,
            article_data.get("description"),
            extracted.body_text,
            article_data.get("publication_date"),
            article_data.get("media") or extracted.media,
            article_data.get("url") or extracted.url,
            article_data.get("canonical_url") or extracted.canonical_url,
            article_data.get("country_origin"),
            article_data.get("continent_code"),
            article_data.get("language"),
            article_data.get("category") or "General",
            article_data.get("relevance") or "Media",
            article_data.get("frequency") or "Media",
            article_data.get("impact") or "Media",
            article_data.get("keywords"),
            article_data.get("location"),
            float(classification.get("confidence") or 0),
            learning.get("score"),
            learning.get("label"),
            learning.get("reason"),
            learning.get("model_version"),
            float((learning.get("reliability") or {}).get("score") or 0) if learning.get("ready") else None,
            classification.get("extraction_reason") or classification.get("reason"),
            extracted.source_id,
        ),
    )
    article_id = int(conn.execute("SELECT last_insert_rowid()").fetchone()[0])
    for detail in classification.get("entity_details") or []:
        conn.execute(
            """
            INSERT INTO entity_details(
              article_id, entity_type, entity_name, quantity, unit, actor, location,
              region, sub_region, country, province, district, alpha2, iso_3166_2,
              geo_country, geo_province, geo_district
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                article_id,
                detail.get("entity_type"),
                detail.get("entity_name"),
                detail.get("quantity"),
                detail.get("unit"),
                detail.get("actor"),
                detail.get("location"),
                detail.get("region"),
                detail.get("sub_region"),
                detail.get("country"),
                detail.get("province"),
                detail.get("district"),
                detail.get("alpha2"),
                detail.get("iso_3166_2"),
                detail.get("geo_country"),
                detail.get("geo_province"),
                detail.get("geo_district"),
            ),
        )
    return article_id
