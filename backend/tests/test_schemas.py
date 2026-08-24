from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.schemas import AiConfigPayload, ArticlePatch, DecisionPayload, DetailPatch, SourcePayload, UpdatePayload


def test_rejection_requires_a_reason_but_acceptance_does_not():
    assert DecisionPayload(decision="accepted").reason is None
    with pytest.raises(ValidationError):
        DecisionPayload(decision="rejected", reason="   ")
    assert DecisionPayload(decision="rejected", reason="No corresponde al tema de busqueda").reason
    with pytest.raises(ValidationError):
        DecisionPayload(decision="accepted", reviewer="   ")


def test_update_limits_and_urls_are_validated_and_deduplicated():
    payload = UpdatePayload(
        urls=["https://example.com/a", "https://example.com/a"],
        queries=["  energia solar  ", "Energia Solar", "restauracion de bosques"],
        max_articles=120,
    )
    assert payload.urls == ["https://example.com/a"]
    assert payload.queries == ["energia solar", "restauracion de bosques"]

    with pytest.raises(ValidationError):
        UpdatePayload(max_articles=1000)
    with pytest.raises(ValidationError):
        UpdatePayload(urls=["file:///etc/passwd"])
    with pytest.raises(ValidationError):
        UpdatePayload(queries=["   "])
    with pytest.raises(ValidationError):
        UpdatePayload(queries=["x" * 201])
    with pytest.raises(ValidationError):
        UpdatePayload(queries=[f"tema {index}" for index in range(21)])


def test_sources_bound_trust_and_block_metadata_hosts():
    with pytest.raises(ValidationError):
        SourcePayload(name="Fuente", url="https://example.com/rss", trust_score=99)
    with pytest.raises(ValidationError):
        SourcePayload(name="Fuente", url="http://169.254.169.254/latest/meta-data")


def test_ai_endpoint_must_be_http_or_https():
    with pytest.raises(ValidationError):
        AiConfigPayload(ai_base_url="ftp://example.com/api")


def test_editable_fields_have_safe_size_and_numeric_limits():
    assert ArticlePatch(title="  Titulo revisado  ").title == "Titulo revisado"
    with pytest.raises(ValidationError):
        ArticlePatch(title="   ")
    with pytest.raises(ValidationError):
        ArticlePatch(description="x" * 10001)
    with pytest.raises(ValidationError):
        DetailPatch(quantity=float("inf"))
    with pytest.raises(ValidationError):
        DetailPatch(quantity=0)
