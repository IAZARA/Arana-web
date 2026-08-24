from __future__ import annotations

from app import pipeline
from app.db import get_conn, init_db
from app.pipeline import create_job, run_update
from app.scraper import Candidate, ExtractedArticle, ExtractionOutcome


def _article(url: str, *, canonical_url: str | None = None, title: str = "Noticia compartida") -> ExtractedArticle:
    return ExtractedArticle(
        url=url,
        canonical_url=canonical_url or url,
        title=title,
        description="Informe sobre energia renovable",
        body_text="La cooperativa inauguro un parque de energia renovable.",
        published="2026-07-20",
        media="example.com",
    )


def _classification(article: ExtractedArticle) -> dict:
    return {
        "article": {
            "title": article.title,
            "description": article.description,
            "publication_date": article.published,
            "media": article.media,
            "url": article.url,
            "canonical_url": article.canonical_url,
        },
        "confidence": 0.75,
        "classification_warning": {
            "category": "ai",
            "message": "La IA no respondio; se aplico clasificacion local.",
        },
    }


def test_run_update_tracks_stages_counters_and_url_only_deduplication(tmp_path, monkeypatch):
    db_path = tmp_path / "pipeline-v03.sqlite3"
    init_db(db_path)
    with get_conn(db_path) as conn:
        conn.execute(
            "INSERT INTO articles(title, url, canonical_url, status) VALUES (?, ?, ?, 'pending')",
            ("Noticia compartida", "https://example.com/existing", "https://example.com/existing"),
        )
        job_id = create_job(conn)

    candidates = [
        Candidate(url="https://example.com/existing", title="Noticia compartida"),
        Candidate(url="https://another.example/syndicated", title="Noticia compartida"),
        Candidate(url="https://example.com/broken"),
        Candidate(url="https://example.com/off-topic"),
        Candidate(url="https://redirect.example/copy"),
    ]
    monkeypatch.setattr(pipeline, "_collect_candidates", lambda _conn, _payload: candidates)

    def fake_outcomes(received, limit, *, queries):
        assert queries == ["energia renovable"]
        assert [candidate.url for candidate in received] == [candidate.url for candidate in candidates[1:]]
        return [
            ExtractionOutcome(
                candidate=candidates[1],
                stage="extracted",
                article=_article(candidates[1].url),
            ),
            ExtractionOutcome(
                candidate=candidates[2],
                stage="failed",
                error_category="timeout",
                error_message="La solicitud supero el tiempo de espera.",
            ),
            ExtractionOutcome(
                candidate=candidates[3],
                stage="irrelevant",
                article=_article(candidates[3].url, title="Deportes"),
            ),
            ExtractionOutcome(
                candidate=candidates[4],
                stage="extracted",
                article=_article(candidates[4].url, canonical_url="https://example.com/existing"),
            ),
        ]

    monkeypatch.setattr(pipeline, "extract_many_with_outcomes", fake_outcomes)
    monkeypatch.setattr(
        pipeline,
        "classify_article",
        lambda _conn, article, *, queries: _classification(article),
    )
    monkeypatch.setattr(pipeline, "apply_learning_score", lambda _conn, _article, result: result)
    grouped: list[int] = []
    monkeypatch.setattr(pipeline, "group_similar_article", lambda _conn, article_id: grouped.append(article_id))

    run_update(job_id, {"max_articles": 10, "queries": ["energia renovable"]}, str(db_path))

    with get_conn(db_path) as conn:
        job = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        items = {
            row["url"]: row
            for row in conn.execute("SELECT * FROM job_items WHERE job_id = ?", (job_id,)).fetchall()
        }
        saved = conn.execute(
            "SELECT id FROM articles WHERE canonical_url = ?",
            ("https://another.example/syndicated",),
        ).fetchone()

    assert job["status"] == "completed"
    assert {
        column: job[column]
        for column in pipeline.JOB_COUNTER_COLUMNS
    } == {
        "discovered_count": 5,
        "duplicate_count": 2,
        "extracted_count": 2,
        "irrelevant_count": 1,
        "classified_count": 1,
        "saved_count": 1,
        "failed_count": 1,
    }
    assert items[candidates[0].url]["stage"] == "duplicate"
    assert items[candidates[1].url]["stage"] == "saved"
    assert items[candidates[1].url]["error_category"] == "ai"
    assert items[candidates[2].url]["stage"] == "failed"
    assert items[candidates[2].url]["error_category"] == "timeout"
    assert items[candidates[3].url]["stage"] == "irrelevant"
    assert items[candidates[4].url]["stage"] == "duplicate"
    assert saved is not None
    assert grouped == [saved["id"]]


def test_classification_failure_is_isolated_from_later_urls(tmp_path, monkeypatch):
    db_path = tmp_path / "pipeline-isolation.sqlite3"
    init_db(db_path)
    with get_conn(db_path) as conn:
        job_id = create_job(conn)

    candidates = [
        Candidate(url="https://example.com/ai-fails"),
        Candidate(url="https://example.com/saves"),
    ]
    monkeypatch.setattr(pipeline, "_collect_candidates", lambda _conn, _payload: candidates)
    monkeypatch.setattr(
        pipeline,
        "extract_many_with_outcomes",
        lambda received, limit, *, queries: [
            ExtractionOutcome(candidate=candidate, stage="extracted", article=_article(candidate.url, title=candidate.url))
            for candidate in received
        ],
    )

    def classify(_conn, article, *, queries):
        if article.url.endswith("ai-fails"):
            raise RuntimeError("Bearer should-not-leak")
        return _classification(article)

    monkeypatch.setattr(pipeline, "classify_article", classify)
    monkeypatch.setattr(pipeline, "apply_learning_score", lambda _conn, _article, result: result)
    monkeypatch.setattr(pipeline, "group_similar_article", lambda _conn, _article_id: None)

    run_update(job_id, {"max_articles": 10, "queries": ["energia renovable"]}, str(db_path))

    with get_conn(db_path) as conn:
        job = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        items = conn.execute(
            "SELECT url, stage, error_category, error_message FROM job_items WHERE job_id = ? ORDER BY id",
            (job_id,),
        ).fetchall()

    assert job["status"] == "completed"
    assert job["failed_count"] == 1
    assert job["saved_count"] == 1
    assert [(row["stage"], row["error_category"]) for row in items] == [
        ("failed", "ai"),
        ("saved", "ai"),
    ]
    assert "should-not-leak" not in items[0]["error_message"]


def test_query_distinct_urls_keep_private_display_but_distinct_identity(
    tmp_path,
    monkeypatch,
):
    db_path = tmp_path / "pipeline-url-identity.sqlite3"
    init_db(db_path)
    with get_conn(db_path) as conn:
        job_id = create_job(conn)

    candidates = [
        Candidate(url="https://news.example/article?id=101&token=first"),
        Candidate(url="https://news.example/article?id=202&token=second"),
    ]
    monkeypatch.setattr(pipeline, "_collect_candidates", lambda _conn, _payload: candidates)
    monkeypatch.setattr(
        pipeline,
        "extract_many_with_outcomes",
        lambda received, limit, *, queries: [
            ExtractionOutcome(
                candidate=candidate,
                stage="extracted",
                article=_article(candidate.url, title=f"Noticia {index}"),
            )
            for index, candidate in enumerate(received, start=1)
        ],
    )
    monkeypatch.setattr(
        pipeline,
        "classify_article",
        lambda _conn, article, *, queries: _classification(article),
    )
    monkeypatch.setattr(pipeline, "apply_learning_score", lambda _conn, _article, result: result)
    monkeypatch.setattr(pipeline, "group_similar_article", lambda _conn, _article_id: None)

    run_update(job_id, {"max_articles": 10, "queries": ["energia renovable"]}, str(db_path))

    with get_conn(db_path) as conn:
        job = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        items = conn.execute(
            "SELECT url, url_fingerprint, stage FROM job_items WHERE job_id = ? ORDER BY id",
            (job_id,),
        ).fetchall()
        saved_count = conn.execute("SELECT COUNT(*) FROM articles").fetchone()[0]

    assert job["discovered_count"] == 2
    assert job["saved_count"] == 2
    assert saved_count == 2
    assert [row["stage"] for row in items] == ["saved", "saved"]
    assert [row["url"] for row in items] == [
        "https://news.example/article",
        "https://news.example/article",
    ]
    assert len({row["url_fingerprint"] for row in items}) == 2
    assert all(len(row["url_fingerprint"]) == 64 for row in items)
    assert "token" not in " ".join(row["url"] for row in items)
    assert "first" not in " ".join(row["url"] for row in items)
    assert "second" not in " ".join(row["url"] for row in items)
