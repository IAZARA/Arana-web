from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


ROOT_DIR = Path(__file__).resolve().parents[2]
BACKEND_DIR = Path(__file__).resolve().parents[1]
load_dotenv(ROOT_DIR / ".env")
load_dotenv(BACKEND_DIR / ".env")


AI_API_KEY_ENV_NAMES = (
    "AI_API_KEY",
    "AZURE_OPENAI_API_KEY",
    "OPENAI_API_KEY",
    "DEEPSEEK_API_KEY",
)
AI_BASE_URL_ENV_NAMES = (
    "AI_BASE_URL",
    "OPENAI_BASE_URL",
    "DEEPSEEK_BASE_URL",
)
AI_MODEL_ENV_NAMES = (
    "AI_MODEL",
    "AZURE_OPENAI_DEPLOYMENT",
    "OPENAI_MODEL",
    "DEEPSEEK_MODEL",
)


def _bool_env(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "y", "si"}


def _int_env(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return int(raw)


def _optional_int_env(name: str) -> int | None:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return None
    return int(raw)


def _float_env(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return float(raw)


def _first_env(*names: str, default: str = "") -> str:
    for name in names:
        raw = os.getenv(name)
        if raw is not None and raw.strip():
            return raw.strip()
    return default


def _path_env(name: str, default: Path) -> Path:
    raw = os.getenv(name)
    if not raw:
        return default
    path = Path(raw)
    return path if path.is_absolute() else ROOT_DIR / path


@dataclass(frozen=True)
class Settings:
    db_path: Path = _path_env("ARANA_WEB_DB_PATH", BACKEND_DIR / "data" / "arana_web.sqlite3")
    excel_path: Path = _path_env(
        "ARANA_WEB_EXCEL_PATH",
        BACKEND_DIR / "data" / "arana_web_data.xlsx",
    )
    auto_import_excel: bool = _bool_env("ARANA_WEB_AUTO_IMPORT_EXCEL", False)
    ai_provider: str = os.getenv("AI_PROVIDER", "").strip().lower()
    ai_api_key: str = _first_env(*AI_API_KEY_ENV_NAMES)
    ai_base_url: str = _first_env(*AI_BASE_URL_ENV_NAMES).rstrip("/")
    ai_model: str = _first_env(*AI_MODEL_ENV_NAMES)
    ai_api_key_header: str = os.getenv("AI_API_KEY_HEADER", "auto").strip().lower()
    ai_response_format: str = os.getenv("AI_RESPONSE_FORMAT", "json_object").strip().lower()
    ai_temperature: float = _float_env("AI_TEMPERATURE", 0.1)
    ai_timeout_seconds: int = _int_env("AI_TIMEOUT_SECONDS", 40)
    ai_max_tokens: int | None = _optional_int_env("AI_MAX_TOKENS")
    azure_openai_endpoint: str = os.getenv("AZURE_OPENAI_ENDPOINT", "").strip().rstrip("/")
    azure_openai_deployment: str = os.getenv("AZURE_OPENAI_DEPLOYMENT", "").strip()
    azure_openai_api_key: str = os.getenv("AZURE_OPENAI_API_KEY", "").strip()
    azure_openai_api_version: str = os.getenv("AZURE_OPENAI_API_VERSION", "2024-06-01").strip()
    crawl4ai_enabled: bool = _bool_env("CRAWL4AI_ENABLED", True)
    crawl4ai_channel: str = os.getenv("CRAWL4AI_CHANNEL", "chrome")
    crawl4ai_timeout_ms: int = int(os.getenv("CRAWL4AI_TIMEOUT_MS", "25000"))
    frontend_origin: str = os.getenv("FRONTEND_ORIGIN", "http://127.0.0.1:5173")
    export_dir: Path = ROOT_DIR / "exports"


settings = Settings()
