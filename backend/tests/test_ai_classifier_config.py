from __future__ import annotations

from types import SimpleNamespace

from app import ai_classifier


def _settings(**overrides):
    values = {
        "ai_provider": "local",
        "ai_api_key": "",
        "ai_base_url": "",
        "ai_model": "",
        "ai_api_key_header": "auto",
        "ai_response_format": "json_object",
        "ai_temperature": 0.1,
        "ai_timeout_seconds": 40,
        "ai_max_tokens": None,
        "azure_openai_endpoint": "",
        "azure_openai_deployment": "",
        "azure_openai_api_key": "",
        "azure_openai_api_version": "2024-06-01",
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_azure_openai_v1_config(monkeypatch):
    monkeypatch.setattr(
        ai_classifier,
        "settings",
        _settings(
            ai_provider="azure-openai-v1",
            azure_openai_endpoint="https://arana-web.openai.azure.com",
            azure_openai_deployment="arana-web-model",
            azure_openai_api_key="secret",
        ),
    )

    config = ai_classifier._active_ai_config()

    assert config is not None
    assert config.url == "https://arana-web.openai.azure.com/openai/v1/chat/completions"
    assert config.headers["api-key"] == "secret"
    assert config.model == "arana-web-model"
    assert config.include_model_in_body is True


def test_azure_openai_legacy_config(monkeypatch):
    monkeypatch.setattr(
        ai_classifier,
        "settings",
        _settings(
            ai_provider="azure-openai-legacy",
            azure_openai_endpoint="https://arana-web.openai.azure.com",
            azure_openai_deployment="legacy-deployment",
            azure_openai_api_key="secret",
            azure_openai_api_version="2024-06-01",
        ),
    )

    config = ai_classifier._active_ai_config()

    assert config is not None
    assert config.url == (
        "https://arana-web.openai.azure.com/openai/deployments/legacy-deployment/"
        "chat/completions?api-version=2024-06-01"
    )
    assert config.headers["api-key"] == "secret"
    assert config.model == "legacy-deployment"
    assert config.include_model_in_body is False


def test_openai_compatible_config_uses_bearer_header(monkeypatch):
    monkeypatch.setattr(
        ai_classifier,
        "settings",
        _settings(
            ai_provider="openai-compatible",
            ai_base_url="https://api.example.com/v1",
            ai_model="provider-model",
            ai_api_key="secret",
        ),
    )

    config = ai_classifier._active_ai_config()

    assert config is not None
    assert config.url == "https://api.example.com/v1/chat/completions"
    assert config.headers["Authorization"] == "Bearer secret"
    assert config.model == "provider-model"
