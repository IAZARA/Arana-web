from __future__ import annotations

from fastapi import HTTPException
import pytest

from app.config import (
    AI_API_KEY_ENV_NAMES,
    AI_BASE_URL_ENV_NAMES,
    AI_MODEL_ENV_NAMES,
    _first_env,
)
from app import main as main_module
from app.main import _merge_env_lines, _temporary_ai_client
from app.schemas import AiConfigPayload


def test_merge_env_lines_updates_existing_and_appends_missing():
    lines = [
        "AI_PROVIDER=local",
        "AI_MODEL=old-model",
        "# keep comment",
    ]

    merged = _merge_env_lines(
        lines,
        {
            "AI_PROVIDER": "openai-compatible",
            "AI_MODEL": "new model",
            "AI_BASE_URL": "https://api.example.com/v1",
        },
    )

    assert "AI_PROVIDER=openai-compatible" in merged
    assert 'AI_MODEL="new model"' in merged
    assert "# keep comment" in merged
    assert "AI_BASE_URL=https://api.example.com/v1" in merged


def test_temporary_ai_client_skips_local_provider():
    client_config, problem = _temporary_ai_client(AiConfigPayload(ai_provider="local"))

    assert client_config is None
    assert problem is not None
    assert problem["skipped"] is True


def test_temporary_ai_client_builds_azure_v1_config():
    client_config, problem = _temporary_ai_client(
        AiConfigPayload(
            ai_provider="azure-openai-v1",
            azure_openai_endpoint="https://arana-web.openai.azure.com",
            azure_openai_deployment="arana-web-model",
            azure_openai_api_key="secret",
        )
    )

    assert problem is None
    assert client_config is not None
    assert client_config["url"] == "https://arana-web.openai.azure.com/openai/v1/chat/completions"
    assert client_config["headers"]["api-key"] == "secret"
    assert client_config["model"] == "arana-web-model"


def test_deepseek_legacy_aliases_are_supported_with_ai_names_first(monkeypatch):
    env_names = set(AI_API_KEY_ENV_NAMES + AI_BASE_URL_ENV_NAMES + AI_MODEL_ENV_NAMES)
    for name in env_names:
        monkeypatch.delenv(name, raising=False)

    monkeypatch.setenv("DEEPSEEK_API_KEY", "legacy-key")
    monkeypatch.setenv("DEEPSEEK_BASE_URL", "https://legacy.example/v1")
    monkeypatch.setenv("DEEPSEEK_MODEL", "legacy-model")
    assert _first_env(*AI_API_KEY_ENV_NAMES) == "legacy-key"
    assert _first_env(*AI_BASE_URL_ENV_NAMES) == "https://legacy.example/v1"
    assert _first_env(*AI_MODEL_ENV_NAMES) == "legacy-model"

    monkeypatch.setenv("AI_API_KEY", "preferred-key")
    monkeypatch.setenv("AI_BASE_URL", "https://preferred.example/v1")
    monkeypatch.setenv("AI_MODEL", "preferred-model")
    assert _first_env(*AI_API_KEY_ENV_NAMES) == "preferred-key"
    assert _first_env(*AI_BASE_URL_ENV_NAMES) == "https://preferred.example/v1"
    assert _first_env(*AI_MODEL_ENV_NAMES) == "preferred-model"


def test_deepseek_key_is_reported_as_present_without_returning_it(monkeypatch):
    marker = "legacy-secret-not-returned"
    monkeypatch.setattr(main_module, "_read_env_values", lambda path: {"DEEPSEEK_API_KEY": marker})

    response = main_module._ai_config_response()

    assert response["values"]["has_ai_api_key"] is True
    assert marker not in repr(response)


def test_connection_test_does_not_send_a_stored_key_to_a_different_endpoint(monkeypatch):
    stored = {
        "ai_provider": "openai-compatible",
        "ai_base_url": "https://trusted.example/v1",
        "ai_model": "model",
        "ai_api_key": "stored-secret",
        "ai_api_key_header": "auto",
        "ai_response_format": "json_object",
        "ai_temperature": 0.1,
        "ai_timeout_seconds": 20,
        "ai_max_tokens": "",
        "azure_openai_endpoint": "",
        "azure_openai_deployment": "",
        "azure_openai_api_key": "",
        "azure_openai_api_version": "2024-06-01",
    }
    proposed = {**stored, "ai_base_url": "https://different.example/v1"}
    monkeypatch.setattr(main_module, "_merged_ai_values", lambda payload: proposed if payload is not None else stored)

    client, problem = main_module._temporary_ai_client(
        AiConfigPayload(ai_provider="openai-compatible", ai_base_url="https://different.example/v1")
    )

    assert client is None
    assert problem is not None
    assert "seguridad" in problem["message"].lower()
    assert "stored-secret" not in repr(problem)


@pytest.mark.parametrize(
    ("endpoint_field", "stored_endpoint", "proposed_endpoint", "missing_secret"),
    [
        ("ai_base_url", "https://trusted.example/v1", "https://different.example/v1", "AI_API_KEY"),
        (
            "azure_openai_endpoint",
            "https://trusted.openai.azure.com",
            "https://different.openai.azure.com",
            "AZURE_OPENAI_API_KEY",
        ),
    ],
)
def test_saving_endpoint_from_different_origin_requires_fresh_corresponding_key(
    monkeypatch,
    endpoint_field,
    stored_endpoint,
    proposed_endpoint,
    missing_secret,
):
    stored = {
        "ai_base_url": "https://trusted.example/v1",
        "azure_openai_endpoint": "https://trusted.openai.azure.com",
    }
    stored[endpoint_field] = stored_endpoint
    writes = []
    monkeypatch.setattr(main_module, "_merged_ai_values", lambda payload: stored)
    monkeypatch.setattr(main_module, "_write_env_updates", lambda path, updates: writes.append(updates))

    with pytest.raises(HTTPException) as exc_info:
        main_module.update_ai_config(AiConfigPayload(**{endpoint_field: proposed_endpoint}))

    assert exc_info.value.status_code == 400
    assert exc_info.value.detail["missing"] == [missing_secret]
    assert "seguridad" in exc_info.value.detail["message"].lower()
    assert writes == []


@pytest.mark.parametrize(
    ("endpoint_field", "endpoint_env_key", "secret_field", "secret_env_key", "stored_endpoint", "proposed_endpoint"),
    [
        (
            "ai_base_url",
            "AI_BASE_URL",
            "ai_api_key",
            "AI_API_KEY",
            "https://trusted.example/v1",
            "https://different.example/v1",
        ),
        (
            "azure_openai_endpoint",
            "AZURE_OPENAI_ENDPOINT",
            "azure_openai_api_key",
            "AZURE_OPENAI_API_KEY",
            "https://trusted.openai.azure.com",
            "https://different.openai.azure.com",
        ),
    ],
)
def test_saving_endpoint_from_different_origin_accepts_fresh_corresponding_key(
    monkeypatch,
    endpoint_field,
    endpoint_env_key,
    secret_field,
    secret_env_key,
    stored_endpoint,
    proposed_endpoint,
):
    stored = {
        "ai_base_url": "https://trusted.example/v1",
        "azure_openai_endpoint": "https://trusted.openai.azure.com",
    }
    stored[endpoint_field] = stored_endpoint
    writes = []
    monkeypatch.setattr(main_module, "_merged_ai_values", lambda payload: stored)
    monkeypatch.setattr(main_module, "_write_env_updates", lambda path, updates: writes.append(updates))
    monkeypatch.setattr(main_module, "_ai_config_response", lambda **kwargs: kwargs)

    response = main_module.update_ai_config(
        AiConfigPayload(**{endpoint_field: proposed_endpoint, secret_field: "fresh-secret"})
    )

    assert writes == [{endpoint_env_key: proposed_endpoint, secret_env_key: "fresh-secret"}]
    assert response["saved"] is True
    assert response["restart_required"] is True


def test_clearing_generic_endpoint_requires_fresh_key_when_default_has_different_origin(monkeypatch):
    stored = {
        "ai_base_url": "https://trusted.example/v1",
        "azure_openai_endpoint": "",
    }
    writes = []
    monkeypatch.setattr(main_module, "_merged_ai_values", lambda payload: stored)
    monkeypatch.setattr(main_module, "_write_env_updates", lambda path, updates: writes.append(updates))

    with pytest.raises(HTTPException) as exc_info:
        main_module.update_ai_config(AiConfigPayload(ai_base_url=""))

    assert exc_info.value.status_code == 400
    assert exc_info.value.detail["missing"] == ["AI_API_KEY"]
    assert writes == []


def test_clearing_generic_endpoint_accepts_fresh_key_for_effective_default(monkeypatch):
    stored = {
        "ai_base_url": "https://trusted.example/v1",
        "azure_openai_endpoint": "",
    }
    writes = []
    monkeypatch.setattr(main_module, "_merged_ai_values", lambda payload: stored)
    monkeypatch.setattr(main_module, "_write_env_updates", lambda path, updates: writes.append(updates))
    monkeypatch.setattr(main_module, "_ai_config_response", lambda **kwargs: kwargs)

    response = main_module.update_ai_config(AiConfigPayload(ai_base_url="", ai_api_key="fresh-secret"))

    assert writes == [{"AI_BASE_URL": "", "AI_API_KEY": "fresh-secret"}]
    assert response["saved"] is True
