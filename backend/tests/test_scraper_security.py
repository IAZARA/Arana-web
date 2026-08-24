from __future__ import annotations

import socket
import sys
from types import ModuleType, SimpleNamespace

import httpx
import pytest

from app import scraper


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/admin",
        "http://169.254.169.254/latest/meta-data",
        "http://10.0.0.5/internal",
        "http://localhost:8000/docs",
        "file:///etc/passwd",
    ],
)
def test_scraper_rejects_local_private_and_metadata_urls(url):
    with pytest.raises(httpx.InvalidURL):
        scraper._validate_public_url(url)


def test_scraper_accepts_public_http_urls():
    scraper._validate_public_url(
        "https://news.example.org/article",
        resolver=lambda _hostname: ("93.184.216.34",),
    )


@pytest.mark.parametrize(
    "resolved_address",
    [
        "10.0.0.8",
        "127.0.0.1",
        "169.254.169.254",
        "0.0.0.0",
        "::1",
        "fc00::1",
    ],
)
def test_scraper_rejects_hostname_when_dns_contains_non_public_ip(resolved_address):
    with pytest.raises(httpx.InvalidURL):
        scraper._validate_public_url(
            "https://apparently-public.example/article",
            resolver=lambda _hostname: ("93.184.216.34", resolved_address),
        )


def test_default_dns_resolver_is_cached(monkeypatch):
    calls: list[str] = []

    def fake_getaddrinfo(hostname, _port, *, type):
        calls.append(hostname)
        assert type == socket.SOCK_STREAM
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]

    scraper._resolve_hostname.cache_clear()
    monkeypatch.setattr(scraper.socket, "getaddrinfo", fake_getaddrinfo)
    try:
        assert scraper._resolve_hostname("cache.example") == ("93.184.216.34",)
        assert scraper._resolve_hostname("cache.example") == ("93.184.216.34",)
    finally:
        scraper._resolve_hostname.cache_clear()

    assert calls == ["cache.example"]


def test_redirect_is_validated_before_following_it(monkeypatch):
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(str(request.url))
        if request.url.host == "public.example":
            return httpx.Response(
                302,
                headers={"location": "http://internal.example/private"},
                request=request,
            )
        pytest.fail("El redirect privado no debe recibir una solicitud")

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(
        scraper,
        "_client",
        lambda: httpx.Client(transport=transport, follow_redirects=False),
    )

    addresses = {
        "public.example": ("93.184.216.34",),
        "internal.example": ("10.0.0.8",),
    }
    with pytest.raises(httpx.InvalidURL):
        scraper.fetch_text(
            "https://public.example/start",
            resolver=lambda hostname: addresses[hostname],
        )

    assert requested == ["https://public.example/start"]


def test_crawl4ai_validates_initial_url_before_import(monkeypatch):
    monkeypatch.setattr(scraper, "_resolve_hostname", lambda _hostname: ("10.0.0.8",))

    with pytest.raises(httpx.InvalidURL):
        scraper.extract_article_with_crawl4ai(
            scraper.Candidate(url="https://internal.example/article")
        )


def test_crawl4ai_does_not_run_without_request_guard_support(monkeypatch):
    fake_module = ModuleType("crawl4ai")

    class FakeConfig:
        def __init__(self, **_kwargs):
            pass

    class NoHookCrawler:
        def __init__(self, **_kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def arun(self, **_kwargs):
            pytest.fail("No debe navegar sin poder instalar la barrera de requests")

    fake_module.AsyncWebCrawler = NoHookCrawler
    fake_module.BrowserConfig = FakeConfig
    fake_module.CrawlerRunConfig = FakeConfig
    fake_module.CacheMode = SimpleNamespace(BYPASS="bypass")
    monkeypatch.setitem(sys.modules, "crawl4ai", fake_module)
    monkeypatch.setattr(scraper, "_resolve_hostname", lambda _hostname: ("93.184.216.34",))

    assert (
        scraper.extract_article_with_crawl4ai(
            scraper.Candidate(url="https://public.example/article")
        )
        is None
    )


def test_crawl4ai_aborts_private_request_before_browser_continues(monkeypatch):
    fake_module = ModuleType("crawl4ai")
    routed_patterns: list[str] = []
    routed_requests = []

    class FakeConfig:
        def __init__(self, **_kwargs):
            pass

    class FakeRoute:
        def __init__(self, url: str):
            self.request = SimpleNamespace(url=url)
            self.aborted = False
            self.continued = False

        async def abort(self):
            self.aborted = True

        async def continue_(self):
            self.continued = True

    class FakePage:
        def __init__(self):
            self.handler = None

        async def route(self, pattern, handler):
            routed_patterns.append(pattern)
            self.handler = handler

    class FakeStrategy:
        def __init__(self):
            self.hooks = {}

        def set_hook(self, name, hook):
            self.hooks[name] = hook

    class FakeCrawler:
        def __init__(self, **_kwargs):
            self.crawler_strategy = FakeStrategy()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def arun(self, **_kwargs):
            page = FakePage()
            hook = self.crawler_strategy.hooks["on_page_context_created"]
            assert await hook(page, context=SimpleNamespace(), config=SimpleNamespace()) is page

            public_route = FakeRoute("https://assets.example/script.js")
            private_route = FakeRoute("http://internal.example/private")
            file_route = FakeRoute("file:///etc/passwd")
            routed_requests.extend([public_route, private_route, file_route])
            await page.handler(public_route)
            await page.handler(private_route)
            await page.handler(file_route)
            return SimpleNamespace(
                success=True,
                url="https://public.example/article",
                markdown="Inauguracion de un parque solar",
                html="",
                metadata={"title": "Inauguracion de un parque solar"},
            )

    fake_module.AsyncWebCrawler = FakeCrawler
    fake_module.BrowserConfig = FakeConfig
    fake_module.CrawlerRunConfig = FakeConfig
    fake_module.CacheMode = SimpleNamespace(BYPASS="bypass")
    monkeypatch.setitem(sys.modules, "crawl4ai", fake_module)
    monkeypatch.setattr(
        scraper,
        "_resolve_hostname",
        lambda hostname: {
            "public.example": ("93.184.216.34",),
            "assets.example": ("1.1.1.1",),
            "internal.example": ("10.0.0.8",),
        }[hostname],
    )

    article = scraper.extract_article_with_crawl4ai(
        scraper.Candidate(url="https://public.example/article")
    )

    assert article is not None
    assert routed_patterns == ["**/*"]
    assert routed_requests[0].continued is True
    assert routed_requests[0].aborted is False
    assert routed_requests[1].aborted is True
    assert routed_requests[1].continued is False
    assert routed_requests[2].aborted is True
    assert routed_requests[2].continued is False


def test_crawl4ai_rejects_a_non_public_final_url(monkeypatch):
    fake_module = ModuleType("crawl4ai")

    class FakeConfig:
        def __init__(self, **_kwargs):
            pass

    class FakeCrawler:
        def __init__(self, **_kwargs):
            self.crawler_strategy = SimpleNamespace(set_hook=lambda *_args: None)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def arun(self, **_kwargs):
            return SimpleNamespace(
                success=True,
                url="http://internal.example/private",
                markdown="contenido",
                html="",
                metadata={},
            )

    fake_module.AsyncWebCrawler = FakeCrawler
    fake_module.BrowserConfig = FakeConfig
    fake_module.CrawlerRunConfig = FakeConfig
    fake_module.CacheMode = SimpleNamespace(BYPASS="bypass")
    monkeypatch.setitem(sys.modules, "crawl4ai", fake_module)
    monkeypatch.setattr(
        scraper,
        "_resolve_hostname",
        lambda hostname: {
            "public.example": ("93.184.216.34",),
            "internal.example": ("10.0.0.8",),
        }[hostname],
    )

    with pytest.raises(httpx.InvalidURL):
        scraper.extract_article_with_crawl4ai(
            scraper.Candidate(url="https://public.example/article")
        )


def test_extract_many_isolates_unexpected_errors_per_candidate(monkeypatch):
    valid_article = scraper.ExtractedArticle(
        url="https://public.example/good",
        canonical_url="https://public.example/good",
        title="Inauguracion de un parque solar",
        description=None,
        body_text="La ciudad inauguro un parque solar durante la jornada.",
        published=None,
        media="public.example",
    )

    def fake_extract(candidate: scraper.Candidate) -> scraper.ExtractedArticle:
        if candidate.url.endswith("/broken"):
            raise ValueError("HTML inesperado")
        return valid_article

    monkeypatch.setattr(scraper, "extract_article", fake_extract)

    result = scraper.extract_many(
        [
            scraper.Candidate(url="https://public.example/broken"),
            scraper.Candidate(url="https://public.example/good"),
        ]
    )

    assert result == [valid_article]
