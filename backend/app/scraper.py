from __future__ import annotations

from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache, partial
import ipaddress
from itertools import islice
import socket
from time import sleep
from urllib.parse import urlencode, urljoin, urlparse

import feedparser
import httpx
import re
from bs4 import BeautifulSoup

from .config import settings
from .diagnostics import EmptyHtmlError, diagnose_exception
from .rules import clean_queries, keyword_match, query_parts


USER_AGENT = "Arana-Web/1.0 (+local web research tool)"
MAX_RESPONSE_BYTES = 5 * 1024 * 1024
MAX_REDIRECTS = 5
MAX_CONCURRENT_EXTRACTIONS = 4
GDELT_DOC_ENDPOINT = "https://api.gdeltproject.org/api/v2/doc/doc"
GOOGLE_NEWS_RSS_ENDPOINT = "https://news.google.com/rss/search"

HostResolver = Callable[[str], Iterable[str]]


@dataclass
class Candidate:
    url: str
    title: str | None = None
    summary: str | None = None
    published: str | None = None
    source_id: int | None = None
    source_name: str | None = None
    is_manual: bool = False


@dataclass
class ExtractedArticle:
    url: str
    canonical_url: str
    title: str
    description: str | None
    body_text: str
    published: str | None
    media: str
    source_id: int | None = None


@dataclass(frozen=True)
class ExtractionOutcome:
    candidate: Candidate
    stage: str
    article: ExtractedArticle | None = None
    error_category: str | None = None
    error_message: str | None = None


def _client() -> httpx.Client:
    return httpx.Client(
        timeout=httpx.Timeout(15.0, connect=8.0),
        follow_redirects=False,
        headers={"User-Agent": USER_AGENT},
    )


@lru_cache(maxsize=512)
def _resolve_hostname(hostname: str) -> tuple[str, ...]:
    """Resolve A/AAAA records once so every validation in a request chain agrees."""

    try:
        records = socket.getaddrinfo(hostname, None, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise httpx.InvalidURL(f"No se pudo resolver el host: {hostname}") from exc
    addresses = tuple(sorted({str(record[4][0]).split("%", 1)[0] for record in records}))
    if not addresses:
        raise httpx.InvalidURL(f"El host no tiene direcciones IP resolubles: {hostname}")
    return addresses


def _validate_public_url(url: str, resolver: HostResolver | None = None) -> None:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise httpx.InvalidURL("Solo se permiten URLs http(s) con host")
    hostname = parsed.hostname.lower().rstrip(".")
    if hostname == "localhost" or hostname.endswith(".localhost") or hostname == "metadata.google.internal":
        raise httpx.InvalidURL("El host local o de metadata no esta permitido")

    try:
        addresses = (ipaddress.ip_address(hostname.split("%", 1)[0]),)
    except ValueError:
        resolved = resolver or _resolve_hostname
        try:
            addresses = tuple(
                ipaddress.ip_address(str(value).split("%", 1)[0])
                for value in resolved(hostname)
            )
        except httpx.InvalidURL:
            raise
        except (OSError, ValueError) as exc:
            raise httpx.InvalidURL(f"No se pudo validar la resolucion DNS de: {hostname}") from exc

    if not addresses:
        raise httpx.InvalidURL(f"El host no tiene direcciones IP resolubles: {hostname}")
    if any(not address.is_global for address in addresses):
        raise httpx.InvalidURL("Las direcciones IP no publicas o de metadata no estan permitidas")


def fetch_text(url: str, *, resolver: HostResolver | None = None) -> tuple[str, str]:
    current_url = url
    with _client() as client:
        for _ in range(MAX_REDIRECTS + 1):
            # Validate immediately before every network hop, including redirects.
            _validate_public_url(current_url, resolver=resolver)
            with client.stream("GET", current_url) as response:
                if response.is_redirect:
                    location = response.headers.get("location")
                    if not location:
                        response.raise_for_status()
                    current_url = urljoin(str(response.url), location)
                    continue
                response.raise_for_status()
                final_url = str(response.url)
                _validate_public_url(final_url, resolver=resolver)
                content_length = response.headers.get("content-length")
                if content_length and int(content_length) > MAX_RESPONSE_BYTES:
                    raise httpx.ResponseNotRead("La respuesta supera el limite permitido")
                chunks: list[bytes] = []
                size = 0
                for chunk in response.iter_bytes():
                    size += len(chunk)
                    if size > MAX_RESPONSE_BYTES:
                        raise httpx.ResponseNotRead("La respuesta supera el limite permitido")
                    chunks.append(chunk)
                encoding = response.encoding or "utf-8"
                return b"".join(chunks).decode(encoding, errors="replace"), final_url
    raise httpx.TooManyRedirects(
        f"La URL supero {MAX_REDIRECTS} redirecciones",
        request=httpx.Request("GET", current_url),
    )


def discover_candidates(
    source_url: str,
    source_id: int | None = None,
    source_name: str | None = None,
    limit: int = 12,
    *,
    queries: Iterable[str] | None = None,
) -> list[Candidate]:
    try:
        text, final_url = fetch_text(source_url)
    except httpx.HTTPError:
        return []

    lowered = text[:300].lower()
    if "<rss" in lowered or "<feed" in lowered or "application/rss" in lowered:
        return _discover_from_feed(text, final_url, source_id, source_name, limit, queries=queries)
    return _discover_from_html(text, final_url, source_id, source_name, limit, queries=queries)


def discover_google_news_candidates(
    queries: Iterable[str] | None = None,
    limit: int = 40,
) -> list[Candidate]:
    searches = clean_queries(queries)
    if not searches or limit <= 0:
        return []

    buckets: list[list[Candidate]] = []
    per_search_limit = max(10, limit // len(searches) + 4)
    for query in searches:
        url = f"{GOOGLE_NEWS_RSS_ENDPOINT}?{urlencode({'q': query})}"
        try:
            parsed = feedparser.parse(url, agent=USER_AGENT)
        except Exception:
            continue

        bucket: list[Candidate] = []
        for entry in parsed.entries[: per_search_limit * 3]:
            link = getattr(entry, "link", None)
            title = getattr(entry, "title", None)
            if not link or not title:
                continue
            source = getattr(entry, "source", {}) or {}
            source_name = source.get("title") if isinstance(source, dict) else None
            summary = BeautifulSoup(getattr(entry, "summary", "") or "", "html.parser").get_text(" ", strip=True)
            bucket.append(
                Candidate(
                    url=link,
                    title=title,
                    summary=summary,
                    published=getattr(entry, "published", None),
                    source_name=source_name or "Google News",
                )
            )
            if len(bucket) >= per_search_limit:
                break
        if bucket:
            buckets.append(bucket)

    candidates: list[Candidate] = []
    seen: set[str] = set()
    for index in range(max((len(bucket) for bucket in buckets), default=0)):
        for bucket in buckets:
            if index >= len(bucket):
                continue
            candidate = bucket[index]
            if candidate.url in seen:
                continue
            seen.add(candidate.url)
            candidates.append(candidate)
            if len(candidates) >= limit:
                return candidates
    return candidates


def _gdelt_query(queries: Iterable[str] | None) -> str:
    expressions: list[str] = []
    for query in clean_queries(queries):
        quoted, parts = query_parts(query)
        safe_parts = [" ".join(part.replace("\\", " ").replace('"', " ").split()) for part in parts]
        safe_parts = [part for part in safe_parts if part]
        if not safe_parts:
            continue
        if quoted:
            expressions.append(f'"{safe_parts[0]}"')
        else:
            joined = " AND ".join(f'"{part}"' for part in safe_parts)
            expressions.append(f"({joined})" if len(safe_parts) > 1 else joined)
    return f"({' OR '.join(expressions)})" if expressions else ""


def discover_news_search_candidates(
    queries: Iterable[str] | None = None,
    limit: int = 30,
    timespan: str = "7d",
) -> list[Candidate]:
    query = _gdelt_query(queries)
    if not query or limit <= 0:
        return []

    try:
        with _client() as client:
            params = {
                "query": query,
                "mode": "ArtList",
                "format": "json",
                "sort": "DateDesc",
                "maxrecords": min(max(limit, 1), 250),
                "timespan": timespan,
            }
            response = client.get(GDELT_DOC_ENDPOINT, params=params)
            if response.status_code == 429:
                sleep(5.5)
                response = client.get(GDELT_DOC_ENDPOINT, params=params)
            response.raise_for_status()
            payload = response.json()
    except (httpx.HTTPError, ValueError):
        return []

    candidates: list[Candidate] = []
    seen: set[str] = set()
    for item in payload.get("articles", []):
        url = item.get("url")
        if not url or url in seen:
            continue
        seen.add(url)
        title = item.get("title")
        domain = item.get("domain") or urlparse(url).netloc
        candidates.append(
            Candidate(
                url=url,
                title=title,
                summary=f"GDELT: {domain}",
                published=item.get("seendate"),
                source_name="GDELT",
            )
        )
    return candidates


def _discover_from_feed(
    text: str,
    final_url: str,
    source_id: int | None,
    source_name: str | None,
    limit: int,
    *,
    queries: Iterable[str] | None = None,
) -> list[Candidate]:
    parsed = feedparser.parse(text)
    candidates: list[Candidate] = []
    for entry in parsed.entries[: limit * 3]:
        title = getattr(entry, "title", "") or ""
        summary = getattr(entry, "summary", "") or ""
        link = getattr(entry, "link", None)
        if not link:
            continue
        if keyword_match(f"{title} {summary} {link}", queries):
            published = getattr(entry, "published", None) or getattr(entry, "updated", None)
            candidates.append(
                Candidate(url=link, title=title, summary=summary, published=published, source_id=source_id, source_name=source_name)
            )
        if len(candidates) >= limit:
            break
    return candidates


def _discover_from_html(
    text: str,
    final_url: str,
    source_id: int | None,
    source_name: str | None,
    limit: int,
    *,
    queries: Iterable[str] | None = None,
) -> list[Candidate]:
    soup = BeautifulSoup(text, "html.parser")
    base_host = urlparse(final_url).netloc
    candidates: list[Candidate] = []
    seen: set[str] = set()
    for link in soup.find_all("a", href=True):
        href = urljoin(final_url, link["href"])
        parsed = urlparse(href)
        if parsed.scheme not in {"http", "https"}:
            continue
        if parsed.netloc and base_host and parsed.netloc != base_host:
            continue
        title = " ".join(link.get_text(" ", strip=True).split())
        haystack = f"{title} {href}"
        if href in seen or not keyword_match(haystack, queries):
            continue
        seen.add(href)
        candidates.append(Candidate(url=href, title=title or None, source_id=source_id, source_name=source_name))
        if len(candidates) >= limit:
            break
    return candidates


def extract_article(candidate: Candidate) -> ExtractedArticle:
    _validate_public_url(candidate.url)
    if settings.crawl4ai_enabled and "news.google.com" not in urlparse(candidate.url).netloc:
        try:
            article = extract_article_with_crawl4ai(candidate)
            if article and article.body_text:
                return article
        except Exception:
            pass

    text, final_url = fetch_text(candidate.url)
    soup = BeautifulSoup(text, "html.parser")
    for element in soup(["script", "style", "noscript", "svg", "form", "nav", "footer", "header"]):
        element.decompose()

    canonical = _meta_content(soup, "link", {"rel": "canonical"}, "href") or final_url
    if "news.google.com" in urlparse(canonical).netloc:
        title = _clean_google_news_title(candidate.title or canonical, candidate.source_name)
        description = candidate.summary
        media = candidate.source_name or "Google News"
        body_text = " ".join(part for part in [title, description] if part)[:4000]
        return ExtractedArticle(
            url=final_url,
            canonical_url=canonical,
            title=title,
            description=description,
            body_text=body_text,
            published=_normalize_date(candidate.published),
            media=media,
            source_id=candidate.source_id,
        )

    title = (
        _meta_content(soup, "meta", {"property": "og:title"}, "content")
        or _meta_content(soup, "meta", {"name": "twitter:title"}, "content")
        or (soup.title.get_text(" ", strip=True) if soup.title else None)
        or candidate.title
        or canonical
    )
    description = (
        _meta_content(soup, "meta", {"name": "description"}, "content")
        or _meta_content(soup, "meta", {"property": "og:description"}, "content")
        or candidate.summary
    )
    published = (
        _meta_content(soup, "meta", {"property": "article:published_time"}, "content")
        or _meta_content(soup, "meta", {"name": "date"}, "content")
        or _meta_content(soup, "time", {}, "datetime")
        or candidate.published
    )
    paragraphs = _article_paragraphs(soup)
    body_text = "\n".join(paragraphs)[:20000]
    media = urlparse(canonical).netloc or urlparse(final_url).netloc
    return ExtractedArticle(
        url=final_url,
        canonical_url=canonical,
        title=" ".join(title.split()),
        description=" ".join(description.split()) if description else None,
        body_text=body_text,
        published=_normalize_date(published),
        media=media,
        source_id=candidate.source_id,
    )


def _install_crawl4ai_request_guard(
    crawler: object,
    resolver: HostResolver | None = None,
) -> bool:
    """Abort non-public HTTP(S) requests before Chromium sends them."""

    strategy = getattr(crawler, "crawler_strategy", None)
    set_hook = getattr(strategy, "set_hook", None)
    if not callable(set_hook):
        # Keeps lightweight/test crawler implementations compatible. Crawl4AI
        # 0.9 exposes this hook through crawler_strategy.
        return False

    async def on_page_context_created(page, context=None, **_kwargs):
        async def validate_route(route) -> None:
            request = getattr(route, "request", None)
            request_url = str(getattr(request, "url", "") or "")
            scheme = urlparse(request_url).scheme.lower()
            if scheme in {"data", "blob"}:
                await route.continue_()
                return
            if scheme not in {"http", "https"}:
                await route.abort()
                return
            try:
                _validate_public_url(request_url, resolver=resolver)
            except Exception:
                await route.abort()
                return
            await route.continue_()

        await page.route("**/*", validate_route)
        return page

    set_hook("on_page_context_created", on_page_context_created)
    return True


def extract_article_with_crawl4ai(candidate: Candidate) -> ExtractedArticle | None:
    import asyncio

    # Keep direct callers from bypassing the same SSRF guard used by extract_article.
    _validate_public_url(candidate.url)

    try:
        from crawl4ai import AsyncWebCrawler, BrowserConfig, CrawlerRunConfig, CacheMode
    except ImportError:
        return None

    async def _run() -> ExtractedArticle | None:
        browser_config = BrowserConfig(
            headless=True,
            channel=settings.crawl4ai_channel,
            chrome_channel=settings.crawl4ai_channel,
            verbose=False,
        )
        run_config = CrawlerRunConfig(
            cache_mode=CacheMode.BYPASS,
            page_timeout=settings.crawl4ai_timeout_ms,
            excluded_tags=["nav", "footer", "header", "form", "script", "style"],
            remove_overlay_elements=True,
            verbose=False,
        )
        async with AsyncWebCrawler(config=browser_config) as crawler:
            if not _install_crawl4ai_request_guard(crawler):
                return None
            result = await crawler.arun(url=candidate.url, config=run_config)
        if not getattr(result, "success", False):
            return None

        final_url = str(getattr(result, "url", None) or candidate.url)
        _validate_public_url(final_url)
        markdown = _markdown_to_text(getattr(result, "markdown", "") or "")
        html = getattr(result, "html", "") or ""
        soup = BeautifulSoup(html, "html.parser") if html else None
        canonical = (
            _meta_content(soup, "link", {"rel": "canonical"}, "href")
            if soup
            else None
        ) or final_url
        title = (
            getattr(result, "metadata", {}).get("title")
            if isinstance(getattr(result, "metadata", None), dict)
            else None
        ) or candidate.title or canonical
        description = (
            getattr(result, "metadata", {}).get("description")
            if isinstance(getattr(result, "metadata", None), dict)
            else None
        ) or candidate.summary
        published = (
            _meta_content(soup, "meta", {"property": "article:published_time"}, "content")
            if soup
            else None
        ) or candidate.published
        media = urlparse(canonical).netloc or urlparse(final_url).netloc or candidate.source_name or "Sin medio"
        return ExtractedArticle(
            url=final_url,
            canonical_url=canonical,
            title=" ".join(str(title).split()),
            description=" ".join(str(description).split()) if description else None,
            body_text=markdown[:20000],
            published=_normalize_date(published),
            media=media,
            source_id=candidate.source_id,
        )

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(_run())
    return None


def _markdown_to_text(markdown: str) -> str:
    text = str(markdown)
    text = re.sub(r"!\[[^\]]*\]\([^)]+\)", "", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"^\s{0,3}#{1,6}\s*", "", text, flags=re.MULTILINE)
    lines = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith(("![", "[Skip", "Skip to", "Menu")):
            continue
        lines.append(line)
    return "\n".join(lines)


def _clean_google_news_title(title: str, source_name: str | None) -> str:
    clean = " ".join(title.split())
    if source_name:
        suffix = f" - {source_name}"
        if clean.endswith(suffix):
            return clean[: -len(suffix)].strip()
    return clean


def _extract_candidate(
    candidate: Candidate,
    *,
    queries: Iterable[str] | None = None,
) -> ExtractionOutcome:
    try:
        article = extract_article(candidate)
    except Exception as exc:  # noqa: BLE001 - one bad URL must not stop the batch.
        diagnostic = diagnose_exception(exc, stage="extraction")
        return ExtractionOutcome(
            candidate=candidate,
            stage="failed",
            error_category=diagnostic.category,
            error_message=diagnostic.message,
        )

    try:
        body_text = str(article.body_text or "")
    except Exception as exc:  # noqa: BLE001 - invalid extractor results remain per-URL failures.
        diagnostic = diagnose_exception(exc, stage="validation")
        return ExtractionOutcome(
            candidate=candidate,
            stage="failed",
            error_category=diagnostic.category,
            error_message=diagnostic.message,
        )

    if not body_text.strip():
        diagnostic = diagnose_exception(EmptyHtmlError(), stage="extraction")
        return ExtractionOutcome(
            candidate=candidate,
            stage="failed",
            article=article,
            error_category=diagnostic.category,
            error_message=diagnostic.message,
        )

    try:
        relevant = candidate.is_manual or queries is None or keyword_match(
            f"{article.title} {article.description or ''} {body_text[:2000]}",
            queries,
        )
    except Exception as exc:  # noqa: BLE001 - malformed extracted content is isolated too.
        diagnostic = diagnose_exception(exc, stage="validation")
        return ExtractionOutcome(
            candidate=candidate,
            stage="failed",
            article=article,
            error_category=diagnostic.category,
            error_message=diagnostic.message,
        )
    if not relevant:
        return ExtractionOutcome(candidate=candidate, stage="irrelevant", article=article)
    return ExtractionOutcome(candidate=candidate, stage="extracted", article=article)


def extract_many_with_outcomes(
    candidates: Iterable[Candidate],
    limit: int = 40,
    *,
    queries: Iterable[str] | None = None,
    max_workers: int = MAX_CONCURRENT_EXTRACTIONS,
) -> list[ExtractionOutcome]:
    """Extract candidates concurrently while retaining a result for every attempted URL.

    Work is submitted in small batches so reaching ``limit`` does not queue an entire
    discovery run unnecessarily. A batch can contain up to three extra successful
    extractions; callers may keep those diagnostics while choosing how many to save.
    """

    if limit <= 0:
        return []
    worker_count = min(
        MAX_CONCURRENT_EXTRACTIONS,
        max(1, int(max_workers)),
        max(1, int(limit)),
    )
    outcomes: list[ExtractionOutcome] = []
    extracted_count = 0
    remaining = iter(candidates)
    execution_queries = None if queries is None else tuple(clean_queries(queries))
    extract_candidate = partial(_extract_candidate, queries=execution_queries)
    with ThreadPoolExecutor(max_workers=worker_count, thread_name_prefix="arana-web-extract") as executor:
        while True:
            batch = list(islice(remaining, worker_count))
            if not batch:
                break
            # executor.map preserves discovery order even when requests finish out of order.
            batch_outcomes = list(executor.map(extract_candidate, batch))
            outcomes.extend(batch_outcomes)
            extracted_count += sum(outcome.stage == "extracted" for outcome in batch_outcomes)
            if extracted_count >= limit:
                break
    return outcomes


def extract_many(
    candidates: Iterable[Candidate],
    limit: int = 40,
    *,
    queries: Iterable[str] | None = None,
) -> list[ExtractedArticle]:
    """Backward-compatible article-only view of concurrent extraction outcomes."""

    extracted = [
        outcome.article
        for outcome in extract_many_with_outcomes(candidates, limit=limit, queries=queries)
        if outcome.stage == "extracted" and outcome.article is not None
    ]
    return extracted[:limit]


def _meta_content(soup: BeautifulSoup, tag_name: str, attrs: dict[str, str], attr_name: str) -> str | None:
    element = soup.find(tag_name, attrs=attrs)
    if not element and tag_name == "time":
        element = soup.find("time")
    if not element:
        return None
    value = element.get(attr_name)
    return str(value).strip() if value else None


def _article_paragraphs(soup: BeautifulSoup) -> list[str]:
    root = soup.find("article") or soup.find("main") or soup.body or soup
    paragraphs: list[str] = []
    for paragraph in root.find_all(["p", "li"]):
        text = " ".join(paragraph.get_text(" ", strip=True).split())
        if len(text) >= 45:
            paragraphs.append(text)
    if not paragraphs:
        text = " ".join(root.get_text(" ", strip=True).split())
        return [text[:12000]] if text else []
    return paragraphs


def _normalize_date(value: str | None) -> str | None:
    if not value:
        return None
    raw = value.strip()
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).date().isoformat()
    except ValueError:
        return raw[:40]
