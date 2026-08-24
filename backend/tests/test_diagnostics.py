from __future__ import annotations

import httpx

from app.diagnostics import diagnose_exception, redact_sensitive_text, safe_url_for_storage


def test_http_diagnostic_preserves_status_but_redacts_url_secrets():
    request = httpx.Request(
        "GET",
        "https://user:password@example.com/private/id?api_key=top-secret",
    )
    response = httpx.Response(503, request=request)
    diagnostic = diagnose_exception(
        httpx.HTTPStatusError("provider failed", request=request, response=response)
    )

    assert diagnostic.category == "http"
    assert "503" in diagnostic.message
    assert "example.com" in diagnostic.message
    assert "password" not in diagnostic.message
    assert "top-secret" not in diagnostic.message
    assert "api_key" not in diagnostic.message


def test_generic_ai_diagnostic_is_bounded_and_redacted():
    diagnostic = diagnose_exception(
        RuntimeError("Authorization: Bearer abcdefghijklmnopqrstuvwxyz123456 token=private-value"),
        stage="ai",
    )

    assert diagnostic.category == "ai"
    assert "abcdefghijklmnopqrstuvwxyz" not in diagnostic.message
    assert "private-value" not in diagnostic.message
    assert len(diagnostic.message) <= 240
    assert "[REDACTED]" in diagnostic.message
    assert "secret" not in redact_sensitive_text("https://example.com/x?token=secret")


def test_safe_url_storage_removes_credentials_query_and_fragment():
    stored = safe_url_for_storage(
        "https://user:password@example.com/news/item?api_key=top-secret#private"
    )

    assert stored == "https://example.com/news/item"
    assert "user" not in stored
    assert "password" not in stored
    assert "top-secret" not in stored
    assert "private" not in stored
