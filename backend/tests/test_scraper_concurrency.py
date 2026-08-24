from __future__ import annotations

from threading import Lock
from time import sleep

import httpx

from app import scraper


def _article(url: str, *, body: str = "La ciudad inauguro un parque solar de gran escala.") -> scraper.ExtractedArticle:
    return scraper.ExtractedArticle(
        url=url,
        canonical_url=url,
        title="Inauguracion de un parque solar",
        description=None,
        body_text=body,
        published=None,
        media="example.com",
    )


def test_extract_many_never_exceeds_four_concurrent_requests(monkeypatch):
    lock = Lock()
    active = 0
    peak = 0

    def fake_extract(candidate: scraper.Candidate) -> scraper.ExtractedArticle:
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        sleep(0.025)
        with lock:
            active -= 1
        return _article(candidate.url)

    monkeypatch.setattr(scraper, "extract_article", fake_extract)
    candidates = [scraper.Candidate(url=f"https://example.com/{index}") for index in range(12)]

    outcomes = scraper.extract_many_with_outcomes(candidates, limit=12, max_workers=99)

    assert peak == scraper.MAX_CONCURRENT_EXTRACTIONS == 4
    assert [outcome.candidate.url for outcome in outcomes] == [candidate.url for candidate in candidates]
    assert {outcome.stage for outcome in outcomes} == {"extracted"}
    assert scraper.extract_many(candidates, limit=2) == [_article(candidates[0].url), _article(candidates[1].url)]


def test_extraction_outcomes_map_errors_and_isolate_urls(monkeypatch):
    def fake_extract(candidate: scraper.Candidate) -> scraper.ExtractedArticle:
        if candidate.url.endswith("timeout"):
            raise httpx.ReadTimeout("token=should-not-leak")
        if candidate.url.endswith("blocked"):
            raise httpx.InvalidURL("https://user:password@internal.test/private?api_key=secret")
        if candidate.url.endswith("empty"):
            return _article(candidate.url, body="")
        return _article(candidate.url)

    monkeypatch.setattr(scraper, "extract_article", fake_extract)
    candidates = [
        scraper.Candidate(url="https://example.com/timeout"),
        scraper.Candidate(url="https://example.com/blocked"),
        scraper.Candidate(url="https://example.com/empty"),
        scraper.Candidate(url="https://example.com/good"),
    ]

    outcomes = scraper.extract_many_with_outcomes(candidates, limit=10)

    assert [(item.stage, item.error_category) for item in outcomes] == [
        ("failed", "timeout"),
        ("failed", "blocked_url"),
        ("failed", "empty_html"),
        ("extracted", None),
    ]
    assert all("secret" not in (item.error_message or "") for item in outcomes)
