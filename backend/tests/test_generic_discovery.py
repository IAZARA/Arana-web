from __future__ import annotations

from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

from app import pipeline, scraper
from app.db import get_conn, init_db


def _article(candidate: scraper.Candidate, body: str) -> scraper.ExtractedArticle:
    return scraper.ExtractedArticle(
        url=candidate.url,
        canonical_url=candidate.url,
        title="Contenido de prueba",
        description=None,
        body_text=body,
        published=None,
        media="example.com",
    )


def test_google_news_builds_one_neutral_search_per_execution_query(monkeypatch):
    requested: list[str] = []

    def fake_parse(url: str, *, agent: str):
        assert agent == scraper.USER_AGENT
        requested.append(url)
        query = parse_qs(urlparse(url).query)["q"][0]
        slug = query.replace(" ", "-")
        return SimpleNamespace(
            entries=[
                SimpleNamespace(
                    link=f"https://news.example/{slug}",
                    title=f"Informe sobre {query}",
                    source={"title": "Medio de prueba"},
                    summary="Resumen",
                    published="2026-08-24",
                )
            ]
        )

    monkeypatch.setattr(scraper.feedparser, "parse", fake_parse)

    candidates = scraper.discover_google_news_candidates(
        ["energia solar", "restauracion de bosques"],
        limit=4,
    )

    assert len(candidates) == 2
    assert [parse_qs(urlparse(url).query) for url in requested] == [
        {"q": ["energia solar"]},
        {"q": ["restauracion de bosques"]},
    ]


def test_gdelt_query_contains_only_the_current_execution_terms(monkeypatch):
    captured: dict = {}

    class FakeResponse:
        status_code = 200

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict:
            return {
                "articles": [
                    {
                        "url": "https://news.example/energia",
                        "title": "Nueva planta solar",
                        "domain": "news.example",
                        "seendate": "20260824T120000Z",
                    }
                ]
            }

    class FakeClient:
        def __enter__(self):
            return self

        def __exit__(self, *_args) -> None:
            return None

        def get(self, url: str, *, params: dict):
            captured.update({"url": url, "params": params})
            return FakeResponse()

    monkeypatch.setattr(scraper, "_client", FakeClient)

    candidates = scraper.discover_news_search_candidates(
        ["energia solar", "restauracion de bosques"],
        limit=8,
        timespan="3d",
    )

    assert captured["url"] == scraper.GDELT_DOC_ENDPOINT
    assert captured["params"]["query"] == '(("energia" AND "solar") OR ("restauracion" AND "de" AND "bosques"))'
    assert captured["params"]["timespan"] == "3d"
    assert candidates[0].url == "https://news.example/energia"


def test_feeds_and_sites_filter_with_execution_queries():
    feed = """
    <rss><channel>
      <item><title>Avanza la energia eolica</title><link>https://example.com/eolica</link></item>
      <item><title>Resultados deportivos</title><link>https://example.com/deportes</link></item>
    </channel></rss>
    """
    html = """
    <html><body>
      <a href="/bosques">Programa de restauracion de bosques</a>
      <a href="/cine">Estrenos de cine</a>
    </body></html>
    """

    feed_candidates = scraper._discover_from_feed(
        feed,
        "https://example.com/feed",
        None,
        "Fuente",
        10,
        queries=["energia eolica"],
    )
    site_candidates = scraper._discover_from_html(
        html,
        "https://example.com/",
        None,
        "Sitio",
        10,
        queries=["restauración de bosques"],
    )

    assert [candidate.url for candidate in feed_candidates] == ["https://example.com/eolica"]
    assert [candidate.url for candidate in site_candidates] == ["https://example.com/bosques"]


def test_post_extraction_filter_uses_queries_but_manual_urls_are_allowed(monkeypatch):
    candidates = [
        scraper.Candidate(url="https://example.com/matching"),
        scraper.Candidate(url="https://example.com/off-topic"),
        scraper.Candidate(url="https://example.com/manual", is_manual=True),
    ]

    def fake_extract(candidate: scraper.Candidate) -> scraper.ExtractedArticle:
        body = (
            "La comunidad amplio su red de energia solar."
            if candidate.url.endswith("matching")
            else "Resultados del torneo regional."
        )
        return _article(candidate, body)

    monkeypatch.setattr(scraper, "extract_article", fake_extract)

    outcomes = scraper.extract_many_with_outcomes(
        candidates,
        limit=10,
        queries=["energia solar"],
        max_workers=2,
    )

    assert [outcome.stage for outcome in outcomes] == [
        "extracted",
        "irrelevant",
        "extracted",
    ]


def test_pipeline_passes_queries_to_each_discovery_source_and_marks_manual_urls(
    tmp_path,
    monkeypatch,
):
    db_path = tmp_path / "generic-discovery.sqlite3"
    init_db(db_path)
    with get_conn(db_path) as conn:
        conn.execute(
            "INSERT INTO sources(name, url, enabled) VALUES (?, ?, 1)",
            ("Fuente tematica", "https://source.example/feed"),
        )

        calls: list[tuple[str, list[str]]] = []

        def google(queries, limit):
            calls.append(("google", list(queries)))
            return [scraper.Candidate(url="https://news.example/google")]

        def gdelt(queries, limit, timespan):
            calls.append(("gdelt", list(queries)))
            return [scraper.Candidate(url="https://news.example/gdelt")]

        def source(url, source_id, source_name, limit, *, queries):
            calls.append(("source", list(queries)))
            return [scraper.Candidate(url="https://source.example/article", source_id=source_id)]

        monkeypatch.setattr(pipeline, "discover_google_news_candidates", google)
        monkeypatch.setattr(pipeline, "discover_news_search_candidates", gdelt)
        monkeypatch.setattr(pipeline, "discover_candidates", source)

        candidates = pipeline._collect_candidates(
            conn,
            {
                "urls": ["https://manual.example/article"],
                "queries": ["  energia solar  "],
                "max_articles": 5,
                "limit_per_source": 2,
                "timespan": "2d",
            },
        )

    assert candidates[0].url == "https://manual.example/article"
    assert candidates[0].is_manual is True
    assert calls == [
        ("google", ["energia solar"]),
        ("gdelt", ["energia solar"]),
        ("source", ["energia solar"]),
    ]
