from __future__ import annotations

from dataclasses import dataclass
import hashlib
import re
from urllib.parse import urlsplit, urlunsplit

import httpx


ERROR_CATEGORIES = frozenset(
    {
        "timeout",
        "blocked_url",
        "http",
        "empty_html",
        "crawler",
        "ai",
        "validation",
    }
)
MAX_ERROR_MESSAGE_LENGTH = 240

_URL_RE = re.compile(r"https?://[^\s<>'\"]+", re.IGNORECASE)
_AUTHORIZATION_RE = re.compile(
    r"(?i)(\bauthorization\b['\"]?\s*[:=]\s*['\"]?)[^,;}]+"
)
_BEARER_RE = re.compile(r"(?i)\bbearer\s+[a-z0-9._~+/=-]+")
_SECRET_VALUE_RE = re.compile(
    r"(?i)(\b(?:api[-_\s]?key|token|access[-_]?token|secret|password|authorization)\b"
    r"['\"]?\s*(?:[:=]\s*|\s+)['\"]?)"
    r"(?:['\"]?)[^\s,;}'\"]+"
)
_LONG_TOKEN_RE = re.compile(r"(?<![\w.-])[A-Za-z0-9_+/=-]{28,}(?![\w.-])")


class EmptyHtmlError(ValueError):
    """The response was valid enough to parse but contained no article text."""


class CrawlerError(RuntimeError):
    """A browser-backed extraction failed without a safer, narrower category."""


@dataclass(frozen=True)
class ErrorDiagnostic:
    category: str
    message: str


def safe_url_for_storage(value: object) -> str:
    """Return a stable per-page URL without credentials, query data, or fragments."""

    raw = str(value or "").strip()
    try:
        parsed = urlsplit(raw)
        hostname = parsed.hostname
    except ValueError:
        hostname = None
        parsed = None
    if parsed is None or not hostname or parsed.scheme.lower() not in {"http", "https"}:
        digest = hashlib.sha256(raw.encode("utf-8", errors="replace")).hexdigest()[:12]
        return f"[URL REDACTADA:{digest}]"

    try:
        port = parsed.port
    except ValueError:
        port = None
    host = f"[{hostname}]" if ":" in hostname and not hostname.startswith("[") else hostname
    netloc = f"{host}:{port}" if port else host
    path = parsed.path or "/"
    path = _SECRET_VALUE_RE.sub(lambda match: f"{match.group(1)}[REDACTED]", path)
    segments = path.split("/")
    for index, segment in enumerate(segments):
        previous = segments[index - 1].lower() if index else ""
        if len(segment) > 128 or previous in {"apikey", "api-key", "api_key", "token", "secret", "password"}:
            segments[index] = "[REDACTED]"
    path = "/".join(segments)[:1024]
    return urlunsplit((parsed.scheme.lower(), netloc, path, "", ""))


def url_fingerprint(value: object) -> str:
    """Return a stable opaque identity while keeping the raw URL out of SQLite."""

    raw = str(value or "").strip()
    return hashlib.sha256(raw.encode("utf-8", errors="replace")).hexdigest()


def _redacted_url(value: str) -> str:
    """Keep only a useful origin while discarding credentials and opaque URL data."""

    try:
        parsed = urlsplit(value.rstrip(".,);]"))
    except ValueError:
        return "[URL REDACTADA]"
    hostname = parsed.hostname
    if not hostname:
        return "[URL REDACTADA]"
    try:
        port = parsed.port
    except ValueError:
        port = None
    host = f"[{hostname}]" if ":" in hostname and not hostname.startswith("[") else hostname
    netloc = f"{host}:{port}" if port else host
    path_hint = "/..." if parsed.path not in {"", "/"} else parsed.path
    return urlunsplit((parsed.scheme.lower(), netloc, path_hint, "", ""))


def redact_sensitive_text(value: object, *, max_length: int = MAX_ERROR_MESSAGE_LENGTH) -> str:
    """Return a bounded diagnostic string with credentials and URL data removed."""

    text = " ".join(str(value or "").split())
    text = _URL_RE.sub(lambda match: _redacted_url(match.group(0)), text)
    text = _AUTHORIZATION_RE.sub(lambda match: f"{match.group(1)}[REDACTED]", text)
    text = _BEARER_RE.sub("Bearer [REDACTED]", text)
    text = _SECRET_VALUE_RE.sub(lambda match: f"{match.group(1)}[REDACTED]", text)
    text = _LONG_TOKEN_RE.sub("[REDACTED]", text)
    if not text:
        text = "Error sin detalle disponible."
    if max_length <= 0:
        return ""
    if len(text) > max_length:
        text = f"{text[: max(0, max_length - 1)].rstrip()}…"
    return text


def categorize_error(exc: BaseException, *, stage: str | None = None) -> str:
    """Map an exception to the stable categories exposed by update diagnostics."""

    if isinstance(exc, (httpx.TimeoutException, TimeoutError)):
        return "timeout"
    if isinstance(exc, httpx.InvalidURL):
        return "blocked_url"
    if isinstance(exc, httpx.HTTPError):
        return "http"
    if isinstance(exc, EmptyHtmlError):
        return "empty_html"
    if isinstance(exc, CrawlerError):
        return "crawler"

    normalized_stage = str(stage or "").strip().lower()
    if normalized_stage in {"ai", "classification", "classifier"}:
        return "ai"
    if normalized_stage in {"crawler", "extraction", "scraper"}:
        return "crawler"
    if normalized_stage in {"validation", "persistence", "database", "sqlite"}:
        return "validation"
    if isinstance(exc, (KeyError, TypeError, ValueError)):
        return "validation"
    return "validation"


def safe_error_message(exc: BaseException, *, category: str | None = None) -> str:
    """Build a useful user-facing message without echoing response bodies or secrets."""

    resolved_category = category or categorize_error(exc)
    if resolved_category == "timeout":
        return "La solicitud superó el tiempo de espera."
    if resolved_category == "blocked_url":
        return "La URL fue bloqueada o no es una dirección pública válida."
    if isinstance(exc, httpx.HTTPStatusError):
        response = getattr(exc, "response", None)
        status_code = getattr(response, "status_code", None)
        request = getattr(exc, "request", None)
        request_url = getattr(request, "url", None)
        status = f" {status_code}" if status_code else ""
        target = f" al consultar {_redacted_url(str(request_url))}" if request_url else ""
        return redact_sensitive_text(f"Error HTTP{status}{target}.")
    if resolved_category == "http":
        return "No se pudo completar la solicitud HTTP."
    if resolved_category == "empty_html":
        return "La página no contenía texto de noticia utilizable."

    prefixes = {
        "crawler": "El extractor no pudo procesar la página",
        "ai": "La clasificación por IA falló",
        "validation": "Los datos no superaron la validación",
    }
    detail = redact_sensitive_text(exc)
    prefix = prefixes.get(resolved_category, "La operación falló")
    return redact_sensitive_text(f"{prefix}: {detail}")


def diagnose_exception(exc: BaseException, *, stage: str | None = None) -> ErrorDiagnostic:
    category = categorize_error(exc, stage=stage)
    return ErrorDiagnostic(category=category, message=safe_error_message(exc, category=category))


# Small aliases keep callers/tests expressive without duplicating redaction logic.
classify_error = categorize_error
redact_error_message = redact_sensitive_text
