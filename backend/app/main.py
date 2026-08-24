from __future__ import annotations

from collections import Counter
from contextlib import asynccontextmanager
import os
from pathlib import Path
import sqlite3
from time import perf_counter
from typing import Any
import importlib.util
from urllib.parse import quote, urlencode, urlparse

from fastapi import BackgroundTasks, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
import httpx

from .config import ROOT_DIR, settings
from .article_service import query_articles, source_metrics
from .db import get_conn, init_db, json_dumps, json_loads, row_to_dict
from .diagnostics import redact_sensitive_text
from .excel_io import article_rows_for_grid, database_has_import, export_workbook, import_workbook
from .local_learning import load_learning_model, model_summary, score_pending_articles, train_learning_model
from .pipeline import create_job, run_update
from .rules import normalize_text, split_keywords, summarize_feedback, update_feedback_counter
from .schemas import (
    AiConfigPayload,
    ArticlePatch,
    BulkDecisionPayload,
    DecisionPayload,
    DetailPatch,
    SourcePayload,
    StoryGroupConfirmPayload,
    UpdatePayload,
)
from .story_similarity import story_group_by_id, story_group_for_article


@asynccontextmanager
async def lifespan(_: FastAPI):
    _initialize_app()
    yield


app = FastAPI(title="Araña Web API", version="1.0.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


AI_CONFIG_FIELDS = {
    "ai_provider": "AI_PROVIDER",
    "ai_base_url": "AI_BASE_URL",
    "ai_model": "AI_MODEL",
    "ai_api_key": "AI_API_KEY",
    "ai_api_key_header": "AI_API_KEY_HEADER",
    "ai_response_format": "AI_RESPONSE_FORMAT",
    "ai_temperature": "AI_TEMPERATURE",
    "ai_timeout_seconds": "AI_TIMEOUT_SECONDS",
    "ai_max_tokens": "AI_MAX_TOKENS",
    "azure_openai_endpoint": "AZURE_OPENAI_ENDPOINT",
    "azure_openai_deployment": "AZURE_OPENAI_DEPLOYMENT",
    "azure_openai_api_key": "AZURE_OPENAI_API_KEY",
    "azure_openai_api_version": "AZURE_OPENAI_API_VERSION",
}
AI_SECRET_ENV_KEYS = {"AI_API_KEY", "AZURE_OPENAI_API_KEY"}
AI_PROVIDER_ALIASES = {
    "azure": "azure-openai-v1",
    "azure-openai": "azure-openai-v1",
    "azure-v1": "azure-openai-v1",
    "azure-legacy": "azure-openai-legacy",
    "openai": "openai-compatible",
    "generic": "openai-compatible",
    "compatible": "openai-compatible",
    "none": "local",
    "off": "local",
    "rules": "local",
}
DEFAULT_AI_BASE_URL = "https://api.openai.com/v1"


def _env_path() -> Path:
    return ROOT_DIR / ".env"


def _format_env_value(value: Any) -> str:
    text = str(value).strip()
    if not text:
        return ""
    if any(char.isspace() for char in text) or "#" in text:
        escaped = text.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    return text


def _format_env_assignment(key: str, value: Any) -> str:
    return f"{key}={_format_env_value(value)}"


def _merge_env_lines(lines: list[str], updates: dict[str, Any]) -> list[str]:
    merged: list[str] = []
    updated_keys: set[str] = set()
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in line:
            merged.append(line)
            continue
        key = line.split("=", 1)[0].strip()
        if key in updates:
            merged.append(_format_env_assignment(key, updates[key]))
            updated_keys.add(key)
        else:
            merged.append(line)

    missing_keys = [key for key in updates if key not in updated_keys]
    if missing_keys:
        if merged and merged[-1].strip():
            merged.append("")
        merged.append("# AI model configuration")
        merged.extend(_format_env_assignment(key, updates[key]) for key in missing_keys)
    return merged


def _write_env_updates(path: Path, updates: dict[str, Any]) -> None:
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(_merge_env_lines(lines, updates)) + "\n", encoding="utf-8")


def _unquote_env_value(value: str) -> str:
    text = value.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in {"'", '"'}:
        text = text[1:-1]
    return text.replace('\\"', '"').replace("\\\\", "\\")


def _read_env_values(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = _unquote_env_value(value)
    return values


def _active_ai_configured() -> bool:
    return bool(
        (settings.ai_api_key and settings.ai_model)
        or (settings.azure_openai_api_key and settings.azure_openai_deployment)
    )


def _ai_config_response(
    *,
    saved: bool = False,
    restart_required: bool = False,
    updated_keys: list[str] | None = None,
) -> dict[str, Any]:
    env_values = _read_env_values(_env_path())

    def value(env_key: str, fallback: Any = "") -> Any:
        return env_values.get(env_key, fallback)

    return {
        "saved": saved,
        "restart_required": restart_required,
        "updated_keys": updated_keys or [],
        "env_path": ".env",
        "active": {
            "provider": settings.ai_provider or "auto",
            "configured": _active_ai_configured(),
            "model": settings.azure_openai_deployment or settings.ai_model,
            "base_url": settings.azure_openai_endpoint or settings.ai_base_url,
        },
        "values": {
            "ai_provider": value("AI_PROVIDER", settings.ai_provider),
            "ai_base_url": value("AI_BASE_URL", settings.ai_base_url),
            "ai_model": value("AI_MODEL", settings.ai_model),
            "ai_api_key_header": value("AI_API_KEY_HEADER", settings.ai_api_key_header),
            "ai_response_format": value("AI_RESPONSE_FORMAT", settings.ai_response_format),
            "ai_temperature": value("AI_TEMPERATURE", settings.ai_temperature),
            "ai_timeout_seconds": value("AI_TIMEOUT_SECONDS", settings.ai_timeout_seconds),
            "ai_max_tokens": value("AI_MAX_TOKENS", settings.ai_max_tokens or ""),
            "azure_openai_endpoint": value("AZURE_OPENAI_ENDPOINT", settings.azure_openai_endpoint),
            "azure_openai_deployment": value("AZURE_OPENAI_DEPLOYMENT", settings.azure_openai_deployment),
            "azure_openai_api_version": value("AZURE_OPENAI_API_VERSION", settings.azure_openai_api_version),
            "has_ai_api_key": bool(
                env_values.get("AI_API_KEY")
                or env_values.get("OPENAI_API_KEY")
                or env_values.get("DEEPSEEK_API_KEY")
                or os.getenv("AI_API_KEY")
                or os.getenv("OPENAI_API_KEY")
                or os.getenv("DEEPSEEK_API_KEY")
            ),
            "has_azure_openai_api_key": bool(env_values.get("AZURE_OPENAI_API_KEY") or os.getenv("AZURE_OPENAI_API_KEY")),
        },
    }


def _payload_values(payload: AiConfigPayload | None) -> dict[str, Any]:
    if payload is None:
        return {}
    return payload.model_dump(exclude_unset=True)


def _merged_ai_values(payload: AiConfigPayload | None) -> dict[str, Any]:
    env_values = _read_env_values(_env_path())
    payload_values = _payload_values(payload)

    def text_value(field: str, env_key: str, fallback: str = "") -> str:
        payload_value = payload_values.get(field)
        if payload_value is not None and str(payload_value).strip():
            return str(payload_value).strip()
        env_value = env_values.get(env_key) or os.getenv(env_key)
        if env_value:
            return str(env_value).strip()
        return fallback

    def numeric_value(field: str, env_key: str, fallback: Any = "") -> Any:
        payload_value = payload_values.get(field)
        if payload_value is not None and str(payload_value).strip():
            return payload_value
        env_value = env_values.get(env_key) or os.getenv(env_key)
        return env_value if env_value not in {None, ""} else fallback

    return {
        "ai_provider": text_value("ai_provider", "AI_PROVIDER", settings.ai_provider),
        "ai_base_url": text_value("ai_base_url", "AI_BASE_URL", settings.ai_base_url or os.getenv("OPENAI_BASE_URL", "")),
        "ai_model": text_value("ai_model", "AI_MODEL", settings.ai_model or os.getenv("OPENAI_MODEL", "")),
        "ai_api_key": text_value("ai_api_key", "AI_API_KEY", settings.ai_api_key or os.getenv("OPENAI_API_KEY", "")),
        "ai_api_key_header": text_value("ai_api_key_header", "AI_API_KEY_HEADER", settings.ai_api_key_header),
        "ai_response_format": text_value("ai_response_format", "AI_RESPONSE_FORMAT", settings.ai_response_format),
        "ai_temperature": numeric_value("ai_temperature", "AI_TEMPERATURE", settings.ai_temperature),
        "ai_timeout_seconds": numeric_value("ai_timeout_seconds", "AI_TIMEOUT_SECONDS", settings.ai_timeout_seconds),
        "ai_max_tokens": numeric_value("ai_max_tokens", "AI_MAX_TOKENS", settings.ai_max_tokens or ""),
        "azure_openai_endpoint": text_value("azure_openai_endpoint", "AZURE_OPENAI_ENDPOINT", settings.azure_openai_endpoint),
        "azure_openai_deployment": text_value("azure_openai_deployment", "AZURE_OPENAI_DEPLOYMENT", settings.azure_openai_deployment),
        "azure_openai_api_key": text_value("azure_openai_api_key", "AZURE_OPENAI_API_KEY", settings.azure_openai_api_key),
        "azure_openai_api_version": text_value("azure_openai_api_version", "AZURE_OPENAI_API_VERSION", settings.azure_openai_api_version),
    }


def _float_or_default(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _int_or_none(value: Any) -> int | None:
    if value in {None, ""}:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _normalize_ai_provider(raw: str, values: dict[str, Any]) -> str:
    provider = AI_PROVIDER_ALIASES.get((raw or "auto").strip().lower(), (raw or "auto").strip().lower())
    if provider != "auto":
        return provider
    if values["azure_openai_endpoint"] and (values["azure_openai_deployment"] or values["ai_model"]):
        return "azure-openai-v1"
    if values["ai_api_key"] and values["ai_model"]:
        return "openai-compatible"
    return "local"


def _azure_v1_base_url(endpoint: str) -> str:
    clean = endpoint.rstrip("/")
    return clean if clean.endswith("/openai/v1") else f"{clean}/openai/v1"


def _api_key_headers(api_key: str, mode: str) -> dict[str, str]:
    headers = {"Content-Type": "application/json"}
    if mode == "api-key":
        headers["api-key"] = api_key
    else:
        headers["Authorization"] = f"Bearer {api_key}"
    return headers


def _generic_header_mode(base_url: str, requested: str) -> str:
    mode = (requested or "auto").strip().lower()
    if mode in {"authorization", "bearer", "api-key"}:
        return mode
    lowered = base_url.lower()
    return "api-key" if ".openai.azure.com" in lowered or ".services.ai.azure.com" in lowered else "authorization"


def _endpoint_origin(value: str | None) -> tuple[str, str, int] | None:
    parsed = urlparse(str(value or "").strip())
    if not parsed.scheme or not parsed.hostname:
        return None
    try:
        port = parsed.port
    except ValueError:
        return None
    scheme = parsed.scheme.lower()
    effective_port = port or (443 if scheme == "https" else 80 if scheme == "http" else 0)
    return scheme, parsed.hostname.lower().rstrip("."), effective_port


def _endpoint_change_problem(payload: AiConfigPayload | None) -> dict[str, Any] | None:
    payload_values = _payload_values(payload)
    if not payload_values:
        return None

    stored_values = _merged_ai_values(None)
    endpoint_overrides = (
        ("ai_base_url", "ai_api_key", "AI_API_KEY"),
        ("azure_openai_endpoint", "azure_openai_api_key", "AZURE_OPENAI_API_KEY"),
    )
    for endpoint_field, secret_field, secret_env_key in endpoint_overrides:
        if endpoint_field not in payload_values:
            continue
        proposed_endpoint = payload_values.get(endpoint_field)
        if endpoint_field == "ai_base_url":
            proposed_endpoint = str(proposed_endpoint or "").strip() or DEFAULT_AI_BASE_URL
            stored_endpoint = str(stored_values.get(endpoint_field) or "").strip() or DEFAULT_AI_BASE_URL
        elif not str(proposed_endpoint or "").strip():
            continue
        else:
            stored_endpoint = str(stored_values.get(endpoint_field) or "")
        endpoint_changed = _endpoint_origin(str(proposed_endpoint)) != _endpoint_origin(stored_endpoint)
        supplied_secret = bool(str(payload_values.get(secret_field) or "").strip())
        if endpoint_changed and not supplied_secret:
            return {
                "ok": False,
                "message": "Por seguridad, ingresa nuevamente la clave al usar un endpoint de otro origen.",
                "missing": [secret_env_key],
            }
    return None


def _temporary_ai_client(payload: AiConfigPayload | None) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    values = _merged_ai_values(payload)
    endpoint_problem = _endpoint_change_problem(payload)
    if endpoint_problem:
        return None, endpoint_problem

    provider = _normalize_ai_provider(values["ai_provider"], values)
    if provider == "local":
        return None, {"ok": False, "skipped": True, "message": "Modo local activo: no hay API externa para probar."}

    if provider == "azure-openai-v1":
        endpoint = values["azure_openai_endpoint"] or values["ai_base_url"]
        model = values["azure_openai_deployment"] or values["ai_model"]
        api_key = values["azure_openai_api_key"] or values["ai_api_key"]
        missing = [name for name, value in {"AZURE_OPENAI_ENDPOINT": endpoint, "AZURE_OPENAI_DEPLOYMENT": model, "AZURE_OPENAI_API_KEY": api_key}.items() if not value]
        if missing:
            return None, {"ok": False, "missing": missing, "message": f"Faltan campos para probar: {', '.join(missing)}."}
        return {
            "provider": provider,
            "label": "Azure OpenAI v1",
            "url": f"{_azure_v1_base_url(endpoint)}/chat/completions",
            "headers": _api_key_headers(api_key, "api-key"),
            "model": model,
            "include_model": True,
            "values": values,
        }, None

    if provider == "azure-openai-legacy":
        endpoint = values["azure_openai_endpoint"] or values["ai_base_url"]
        deployment = values["azure_openai_deployment"] or values["ai_model"]
        api_key = values["azure_openai_api_key"] or values["ai_api_key"]
        missing = [name for name, value in {"AZURE_OPENAI_ENDPOINT": endpoint, "AZURE_OPENAI_DEPLOYMENT": deployment, "AZURE_OPENAI_API_KEY": api_key}.items() if not value]
        if missing:
            return None, {"ok": False, "missing": missing, "message": f"Faltan campos para probar: {', '.join(missing)}."}
        query = urlencode({"api-version": values["azure_openai_api_version"] or "2024-06-01"})
        return {
            "provider": provider,
            "label": "Azure OpenAI legacy",
            "url": f"{endpoint.rstrip('/')}/openai/deployments/{quote(deployment)}/chat/completions?{query}",
            "headers": _api_key_headers(api_key, "api-key"),
            "model": deployment,
            "include_model": False,
            "values": values,
        }, None

    base_url = values["ai_base_url"] or DEFAULT_AI_BASE_URL
    model = values["ai_model"]
    api_key = values["ai_api_key"]
    missing = [name for name, value in {"AI_MODEL": model, "AI_API_KEY": api_key}.items() if not value]
    if missing:
        return None, {"ok": False, "missing": missing, "message": f"Faltan campos para probar: {', '.join(missing)}."}
    return {
        "provider": provider,
        "label": "OpenAI-compatible",
        "url": f"{base_url.rstrip('/')}/chat/completions",
        "headers": _api_key_headers(api_key, _generic_header_mode(base_url, values["ai_api_key_header"])),
        "model": model,
        "include_model": True,
        "values": values,
    }, None


def _test_ai_connection(payload: AiConfigPayload | None) -> dict[str, Any]:
    client_config, problem = _temporary_ai_client(payload)
    if problem:
        return problem

    assert client_config is not None
    values = client_config["values"]
    request_payload: dict[str, Any] = {
        "messages": [
            {"role": "system", "content": "Responde solo JSON valido."},
            {"role": "user", "content": 'Devuelve exactamente {"ok": true}.'},
        ],
        "temperature": 0,
        "max_tokens": min(_int_or_none(values["ai_max_tokens"]) or 32, 64),
    }
    if client_config["include_model"]:
        request_payload["model"] = client_config["model"]
    if values["ai_response_format"] not in {"", "none", "off", "false"}:
        request_payload["response_format"] = {"type": values["ai_response_format"]}

    timeout = min(max(_float_or_default(values["ai_timeout_seconds"], 20), 5), 45)
    started = perf_counter()
    try:
        with httpx.Client(timeout=timeout) as client:
            response = client.post(client_config["url"], headers=client_config["headers"], json=request_payload)
            elapsed_ms = int((perf_counter() - started) * 1000)
            response.raise_for_status()
            response.json()
    except httpx.HTTPStatusError as exc:
        elapsed_ms = int((perf_counter() - started) * 1000)
        detail = exc.response.text[:500]
        return {
            "ok": False,
            "provider": client_config["provider"],
            "model": client_config["model"],
            "url": client_config["url"],
            "status_code": exc.response.status_code,
            "latency_ms": elapsed_ms,
            "message": f"El proveedor respondio con HTTP {exc.response.status_code}.",
            "detail": detail,
        }
    except Exception as exc:  # noqa: BLE001 - response goes to UI as a connection diagnostic.
        elapsed_ms = int((perf_counter() - started) * 1000)
        return {
            "ok": False,
            "provider": client_config["provider"],
            "model": client_config["model"],
            "url": client_config["url"],
            "latency_ms": elapsed_ms,
            "message": f"No se pudo conectar: {exc}",
        }

    return {
        "ok": True,
        "provider": client_config["provider"],
        "label": client_config["label"],
        "model": client_config["model"],
        "url": client_config["url"],
        "status_code": response.status_code,
        "latency_ms": elapsed_ms,
        "message": "Conexion correcta: el proveedor respondio a una llamada corta.",
    }


def _initialize_app() -> None:
    init_db()
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE jobs
            SET status = 'failed', progress = 100,
                message = 'Proceso interrumpido por un reinicio del backend',
                finished_at = CURRENT_TIMESTAMP
            WHERE status IN ('queued', 'running')
            """
        )
    if settings.auto_import_excel and settings.excel_path.exists():
        with get_conn() as conn:
            already_imported = database_has_import(conn)
        if not already_imported:
            import_workbook(settings.excel_path)
    with get_conn() as conn:
        if load_learning_model(conn) is None:
            train_learning_model(conn)
            score_pending_articles(conn)


@app.get("/api/health")
def health() -> dict[str, Any]:
    with get_conn() as conn:
        imported = database_has_import(conn)
        learning_model = load_learning_model(conn)
    return {
        "ok": True,
        "excel_exists": settings.excel_path.exists(),
        "imported": imported,
        "ai_provider": settings.ai_provider or "auto",
        "ai_configured": bool((settings.ai_api_key and settings.ai_model) or (settings.azure_openai_api_key and settings.azure_openai_deployment)),
        "ai_model": settings.azure_openai_deployment or settings.ai_model,
        "crawl4ai_enabled": settings.crawl4ai_enabled,
        "crawl4ai_available": importlib.util.find_spec("crawl4ai") is not None,
        "crawl4ai_channel": settings.crawl4ai_channel,
        "learning_model": model_summary(learning_model),
    }


@app.get("/api/config")
def get_config() -> dict[str, Any]:
    return _ai_config_response()


@app.patch("/api/config/ai")
def update_ai_config(payload: AiConfigPayload) -> dict[str, Any]:
    endpoint_problem = _endpoint_change_problem(payload)
    if endpoint_problem:
        raise HTTPException(status_code=400, detail=endpoint_problem)

    updates: dict[str, Any] = {}
    for field, value in payload.model_dump(exclude_unset=True).items():
        env_key = AI_CONFIG_FIELDS[field]
        if value is None:
            continue
        if isinstance(value, str):
            value = value.strip()
            if env_key in AI_SECRET_ENV_KEYS and not value:
                continue
        updates[env_key] = value

    if not updates:
        return _ai_config_response()

    _write_env_updates(_env_path(), updates)
    return _ai_config_response(saved=True, restart_required=True, updated_keys=sorted(updates))


@app.post("/api/config/ai/test")
def test_ai_config(payload: AiConfigPayload | None = None) -> dict[str, Any]:
    return _test_ai_connection(payload)


@app.post("/api/import-excel")
def import_excel(path: str | None = None, force: bool = False) -> dict[str, Any]:
    target = Path(path) if path else settings.excel_path
    result = import_workbook(target, force=force)
    if result.get("imported"):
        with get_conn() as conn:
            result["learning_model"] = train_learning_model(conn)
            result["scored_pending"] = score_pending_articles(conn)
    return result


@app.post("/api/update")
def update(payload: UpdatePayload, background_tasks: BackgroundTasks) -> dict[str, Any]:
    with get_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        active = conn.execute(
            "SELECT id, status FROM jobs WHERE status IN ('queued', 'running') ORDER BY id DESC LIMIT 1"
        ).fetchone()
        if active:
            conn.commit()
            return {"job_id": active["id"], "status": active["status"], "already_running": True}
        job_id = create_job(conn)
    background_tasks.add_task(run_update, job_id, payload.model_dump(), str(settings.db_path))
    return {"job_id": job_id, "status": "queued", "already_running": False}


JOB_COUNTER_FIELDS = (
    "discovered_count",
    "duplicate_count",
    "extracted_count",
    "irrelevant_count",
    "classified_count",
    "saved_count",
    "failed_count",
)


def _job_response(conn: sqlite3.Connection, row: sqlite3.Row, *, include_items: bool) -> dict[str, Any]:
    data = row_to_dict(row) or {}
    data["errors"] = [
        redact_sensitive_text(error)
        for error in json_loads(data.pop("errors_json", "[]"), [])
    ]
    data["counters"] = {field.removesuffix("_count"): int(data.get(field) or 0) for field in JOB_COUNTER_FIELDS}
    if include_items:
        items = [
            row_to_dict(item)
            for item in conn.execute(
                "SELECT * FROM job_items WHERE job_id = ? ORDER BY id",
                (row["id"],),
            ).fetchall()
        ]
        data["items"] = items
        data["incidents"] = [
            item
            for item in items
            if item.get("error_category") or item.get("stage") == "failed"
        ]
    return data


@app.get("/api/jobs")
def list_jobs(
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
) -> dict[str, Any]:
    with get_conn() as conn:
        total = int(conn.execute("SELECT COUNT(*) AS count FROM jobs").fetchone()["count"])
        rows = conn.execute(
            "SELECT * FROM jobs ORDER BY id DESC LIMIT ? OFFSET ?",
            (limit, offset),
        ).fetchall()
        items = [_job_response(conn, row, include_items=False) for row in rows]
    return {"items": items, "total": total, "limit": limit, "offset": offset}


@app.get("/api/jobs/{job_id}")
def get_job(job_id: int) -> dict[str, Any]:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Job no encontrado")
        return _job_response(conn, row, include_items=True)


@app.get("/api/articles")
def list_articles(
    status: str = Query("pending", pattern="^(pending|accepted|rejected|historic|all)$"),
    search: str = "",
    date_from: str | None = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    date_to: str | None = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    country: str | None = None,
    entity: str | None = None,
    source_id: int | None = Query(None, ge=1),
    source: str | None = None,
    confidence_min: float | None = Query(None, ge=0, le=1),
    confidence_max: float | None = Query(None, ge=0, le=1),
    affinity_min: float | None = Query(None, ge=0, le=1),
    affinity_max: float | None = Query(None, ge=0, le=1),
    has_duplicates: bool | None = None,
    sort: str = Query("priority", pattern="^(priority|created_at|publication_date|confidence|affinity|title|media|country)$"),
    order: str = Query("desc", pattern="^(asc|desc)$"),
    limit: int = Query(150, ge=1, le=1000),
    offset: int = Query(0, ge=0),
) -> dict[str, Any]:
    with get_conn() as conn:
        return query_articles(
            conn,
            status=status,
            search=search,
            date_from=date_from,
            date_to=date_to,
            country=country,
            entity=entity,
            source_id=source_id,
            source=source,
            confidence_min=confidence_min,
            confidence_max=confidence_max,
            affinity_min=affinity_min,
            affinity_max=affinity_max,
            has_duplicates=has_duplicates,
            sort=sort,
            order=order,
            limit=limit,
            offset=offset,
        )


@app.get("/api/articles/{article_id}")
def get_article(article_id: int) -> dict[str, Any]:
    with get_conn() as conn:
        article = _article_with_details(conn, article_id)
    if not article:
        raise HTTPException(status_code=404, detail="Articulo no encontrado")
    return article


@app.get("/api/data")
def get_data() -> dict[str, Any]:
    return article_rows_for_grid(settings.db_path)


@app.patch("/api/articles/{article_id}")
def patch_article(article_id: int, payload: ArticlePatch) -> dict[str, Any]:
    updates = payload.model_dump(exclude_unset=True)
    if not updates:
        return get_article(article_id)
    if updates.get("title") is None and "title" in updates:
        raise HTTPException(status_code=400, detail="El titulo no puede quedar vacio")
    allowed = set(ArticlePatch.model_fields.keys())
    if not set(updates).issubset(allowed):
        raise HTTPException(status_code=400, detail="Campo no editable")
    with get_conn() as conn:
        article = conn.execute(
            "SELECT id, status, decision_reason_code FROM articles WHERE id = ?",
            (article_id,),
        ).fetchone()
        if not article:
            raise HTTPException(status_code=404, detail="Articulo no encontrado")
        set_clause = ", ".join(f"{key} = ?" for key in updates)
        conn.execute(
            f"UPDATE articles SET {set_clause}, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (*updates.values(), article_id),
        )
        changed_fields = set(updates)
        status = str(article["status"])
        preference_fields_changed = bool(changed_fields & {"title", "description"})
        affinity_fields_changed = bool(changed_fields & {"title", "description", "keywords"})
        if status == "pending" and affinity_fields_changed:
            score_pending_articles(conn)
        elif (
            status in {"accepted", "rejected"}
            and article["decision_reason_code"] != "duplicate"
            and preference_fields_changed
        ):
            train_learning_model(conn)
            score_pending_articles(conn)
        elif status == "historic" and affinity_fields_changed:
            train_learning_model(conn)
            score_pending_articles(conn)
    return get_article(article_id)


DECISION_STATES = {"accepted", "rejected"}
SOURCE_TRUST_DELTAS = {"accepted": 0.03, "rejected": -0.04}


def _adjust_feedback_effects(
    conn: sqlite3.Connection,
    *,
    media: str | None,
    keywords: str | None,
    decision: str,
    delta: int,
) -> None:
    accepted = decision == "accepted"
    update_feedback_counter(conn, "media", media or "sin_medio", accepted, delta=delta)
    for keyword in split_keywords(keywords):
        update_feedback_counter(conn, "keyword", keyword, accepted, delta=delta)


def _adjust_source_effect(
    conn: sqlite3.Connection,
    *,
    source_id: int | None,
    decision: str,
    delta: int,
    applied_trust_delta: float | None = None,
) -> float:
    if not source_id:
        return 0.0
    count_column = "accepted_count" if decision == "accepted" else "rejected_count"
    row = conn.execute(
        f"SELECT {count_column} AS decision_count, trust_score FROM sources WHERE id = ?",
        (source_id,),
    ).fetchone()
    if not row:
        return 0.0

    current_count = int(row["decision_count"] or 0)
    if delta < 0 and current_count <= 0:
        return 0.0
    next_count = max(0, current_count + delta)
    nominal_delta = SOURCE_TRUST_DELTAS[decision]
    trust_adjustment = nominal_delta if delta > 0 else -(applied_trust_delta if applied_trust_delta is not None else nominal_delta)
    current_trust = float(row["trust_score"] or 0)
    next_trust = min(1.0, max(0.0, current_trust + trust_adjustment))
    conn.execute(
        f"UPDATE sources SET {count_column} = ?, trust_score = ? WHERE id = ?",
        (next_count, next_trust, source_id),
    )
    return next_trust - current_trust


def _active_decision_event(conn: sqlite3.Connection, article_id: int) -> sqlite3.Row | None:
    return conn.execute(
        """
        SELECT * FROM decision_events
        WHERE article_id = ? AND effects_active = 1
        ORDER BY id DESC
        LIMIT 1
        """,
        (article_id,),
    ).fetchone()


def _reverse_previous_decision(
    conn: sqlite3.Connection,
    article: sqlite3.Row,
    previous_decision: str,
    active_event: sqlite3.Row | None,
) -> None:
    event_matches = active_event is not None and active_event["decision"] == previous_decision
    media = active_event["feedback_media"] if event_matches else article["media"]
    keywords = active_event["feedback_keywords"] if event_matches else article["keywords"]
    source_id = active_event["source_id"] if event_matches else article["source_id"]
    trust_delta = float(active_event["source_trust_delta"] or 0) if event_matches else None
    _adjust_feedback_effects(
        conn,
        media=media,
        keywords=keywords,
        decision=previous_decision,
        delta=-1,
    )
    _adjust_source_effect(
        conn,
        source_id=source_id,
        decision=previous_decision,
        delta=-1,
        applied_trust_delta=trust_delta,
    )
    if active_event is not None:
        conn.execute("UPDATE decision_events SET effects_active = 0 WHERE id = ?", (active_event["id"],))


def _effectful_decision(status: str, reason_code: str | None) -> str | None:
    if status not in DECISION_STATES or reason_code == "duplicate":
        return None
    return status


def _apply_decision_in_conn(
    conn: sqlite3.Connection,
    article_id: int,
    payload: DecisionPayload,
) -> bool:
    """Persist one decision and return whether learning effects changed."""

    if payload.decision not in DECISION_STATES:
        raise HTTPException(status_code=400, detail="decision debe ser accepted o rejected")
    article = conn.execute("SELECT * FROM articles WHERE id = ?", (article_id,)).fetchone()
    if not article:
        raise HTTPException(status_code=404, detail="Articulo no encontrado")
    previous_decision = str(article["status"])
    previous_reason_code = article["decision_reason_code"]
    next_reason_code = payload.reason_code
    previous_effect = _effectful_decision(previous_decision, previous_reason_code)
    next_effect = _effectful_decision(payload.decision, next_reason_code)
    effects_changed = previous_effect != next_effect
    active_event = _active_decision_event(conn, article_id)

    event_active = 0
    source_trust_delta = 0.0
    if effects_changed:
        if previous_effect:
            _reverse_previous_decision(conn, article, previous_effect, active_event)
        elif active_event is not None:
            conn.execute("UPDATE decision_events SET effects_active = 0 WHERE id = ?", (active_event["id"],))

        if next_effect:
            _adjust_feedback_effects(
                conn,
                media=article["media"],
                keywords=article["keywords"],
                decision=next_effect,
                delta=1,
            )
            source_trust_delta = _adjust_source_effect(
                conn,
                source_id=article["source_id"],
                decision=next_effect,
                delta=1,
            )
            event_active = 1
    elif next_effect and active_event is None:
        # Existing v0.2 databases can contain decisions without an event
        # ledger. Register the already-applied effect without applying twice.
        source_trust_delta = SOURCE_TRUST_DELTAS[next_effect] if article["source_id"] else 0.0
        event_active = 1

    conn.execute(
        """
        UPDATE articles
        SET status = ?, reviewer = ?, validation_reason = ?, decision_reason_code = ?,
            decision_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP
        WHERE id = ?
        """,
        (payload.decision, payload.reviewer, payload.reason, next_reason_code, article_id),
    )
    conn.execute(
        """
        INSERT INTO decision_events(
          article_id, previous_decision, decision, reviewer, reason, reason_code,
          feedback_media, feedback_keywords, source_id, source_trust_delta, effects_active
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            article_id,
            previous_decision,
            payload.decision,
            payload.reviewer,
            payload.reason,
            next_reason_code,
            article["media"],
            article["keywords"],
            article["source_id"],
            source_trust_delta,
            event_active,
        ),
    )
    return effects_changed


@app.post("/api/articles/{article_id}/decision")
def decide_article(article_id: int, payload: DecisionPayload) -> dict[str, Any]:
    with get_conn() as conn:
        effects_changed = _apply_decision_in_conn(conn, article_id, payload)
        if effects_changed:
            train_learning_model(conn)
            score_pending_articles(conn)
    return get_article(article_id)


@app.post("/api/articles/bulk-decision")
def bulk_decide_articles(payload: BulkDecisionPayload) -> dict[str, Any]:
    updated_ids: list[int] = []
    failed: list[dict[str, Any]] = []
    effects_changed = False
    with get_conn() as conn:
        for article_id in payload.article_ids:
            conn.execute("SAVEPOINT bulk_article")
            try:
                changed = _apply_decision_in_conn(conn, article_id, payload)
                conn.execute("RELEASE SAVEPOINT bulk_article")
                effects_changed = effects_changed or changed
                updated_ids.append(article_id)
            except HTTPException as exc:
                conn.execute("ROLLBACK TO SAVEPOINT bulk_article")
                conn.execute("RELEASE SAVEPOINT bulk_article")
                failed.append({"article_id": article_id, "error": str(exc.detail)})
            except Exception:
                conn.execute("ROLLBACK TO SAVEPOINT bulk_article")
                conn.execute("RELEASE SAVEPOINT bulk_article")
                raise
        if effects_changed:
            train_learning_model(conn)
            score_pending_articles(conn)
        items = [_article_with_details(conn, article_id) for article_id in updated_ids]
    return {"updated": len(updated_ids), "failed": failed, "items": items}


@app.post("/api/story-groups/{group_id}/confirm")
def confirm_story_group(
    group_id: int,
    payload: StoryGroupConfirmPayload | None = None,
) -> dict[str, Any]:
    confirmation = payload or StoryGroupConfirmPayload()
    effects_changed = False
    with get_conn() as conn:
        group = story_group_by_id(conn, group_id)
        if not group:
            raise HTTPException(status_code=404, detail="Grupo de noticias no encontrado")
        if group["status"] == "confirmed":
            return group
        if group["status"] != "possible":
            raise HTTPException(status_code=409, detail="El grupo ya no esta disponible para confirmar")
        if len(group["members"]) < 2:
            raise HTTPException(status_code=409, detail="El grupo necesita al menos dos versiones")

        for member in group["members"]:
            if member["is_primary"]:
                continue
            duplicate_payload = DecisionPayload(
                decision="rejected",
                reviewer=confirmation.reviewer,
                reason=confirmation.reason,
                reason_code="duplicate",
            )
            effects_changed = _apply_decision_in_conn(conn, int(member["id"]), duplicate_payload) or effects_changed

        conn.execute(
            """
            UPDATE story_groups
            SET status = 'confirmed', confirmed_by = ?, confirmed_at = CURRENT_TIMESTAMP,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (confirmation.reviewer, group_id),
        )
        if effects_changed:
            train_learning_model(conn)
            score_pending_articles(conn)
        confirmed = story_group_by_id(conn, group_id)
    return confirmed or {}


@app.patch("/api/entity-details/{detail_id}")
def patch_detail(detail_id: int, payload: DetailPatch) -> dict[str, Any]:
    updates = payload.model_dump(exclude_unset=True)
    if not updates:
        with get_conn() as conn:
            row = conn.execute("SELECT * FROM entity_details WHERE id = ?", (detail_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Detalle no encontrado")
        return row_to_dict(row)

    allowed = set(DetailPatch.model_fields.keys())
    if not set(updates).issubset(allowed):
        raise HTTPException(status_code=400, detail="Campo no editable")
    with get_conn() as conn:
        exists = conn.execute("SELECT id FROM entity_details WHERE id = ?", (detail_id,)).fetchone()
        if not exists:
            raise HTTPException(status_code=404, detail="Detalle no encontrado")
        set_clause = ", ".join(f"{key} = ?" for key in updates)
        conn.execute(f"UPDATE entity_details SET {set_clause} WHERE id = ?", (*updates.values(), detail_id))
        row = conn.execute("SELECT * FROM entity_details WHERE id = ?", (detail_id,)).fetchone()
    return row_to_dict(row)


@app.get("/api/sources")
def list_sources() -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM sources ORDER BY enabled DESC, trust_score DESC, name").fetchall()
    return [row_to_dict(row) for row in rows]


@app.get("/api/sources/{source_id}/metrics")
def get_source_metrics(source_id: int) -> dict[str, Any]:
    with get_conn() as conn:
        metrics = source_metrics(conn, source_id)
    if metrics is None:
        raise HTTPException(status_code=404, detail="Fuente no encontrada")
    return metrics


@app.post("/api/sources")
def create_source(payload: SourcePayload) -> dict[str, Any]:
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO sources(name, url, enabled, trust_score)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(url) DO UPDATE SET
              name = excluded.name,
              enabled = excluded.enabled,
              trust_score = excluded.trust_score
            """,
            (payload.name, payload.url, int(payload.enabled), payload.trust_score),
        )
        row = conn.execute("SELECT * FROM sources WHERE url = ?", (payload.url,)).fetchone()
    return row_to_dict(row)


@app.patch("/api/sources/{source_id}")
def update_source(source_id: int, payload: SourcePayload) -> dict[str, Any]:
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE sources
            SET name = ?, url = ?, enabled = ?, trust_score = ?
            WHERE id = ?
            """,
            (payload.name, payload.url, int(payload.enabled), payload.trust_score, source_id),
        )
        row = conn.execute("SELECT * FROM sources WHERE id = ?", (source_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Fuente no encontrada")
    return row_to_dict(row)


@app.get("/api/rules")
def rules() -> dict[str, Any]:
    with get_conn() as conn:
        aliases = conn.execute(
            "SELECT entity_type, alias, canonical FROM entity_aliases ORDER BY entity_type, alias"
        ).fetchall()
        options = conn.execute("SELECT field, value FROM validation_options ORDER BY field, value").fetchall()
        geo = conn.execute("SELECT country_origin, alpha2, region, geo FROM geo_locations ORDER BY country_origin").fetchall()
        feedback = summarize_feedback(conn)
    grouped_aliases: dict[str, list[dict[str, str]]] = {}
    for row in aliases:
        grouped_aliases.setdefault(row["entity_type"], []).append(
            {"alias": row["alias"], "canonical": row["canonical"]}
        )
    grouped_options: dict[str, list[str]] = {}
    for row in options:
        grouped_options.setdefault(row["field"], []).append(row["value"])
    return {
        "entity_aliases": grouped_aliases,
        "validation_options": grouped_options,
        "geo_locations": [row_to_dict(row) for row in geo],
        "feedback": feedback,
    }


@app.get("/api/stats")
def stats() -> dict[str, Any]:
    with get_conn() as conn:
        status_counts = conn.execute("SELECT status, COUNT(*) AS count FROM articles GROUP BY status").fetchall()
        imported_count = conn.execute("SELECT COUNT(*) AS count FROM imported_rows").fetchone()["count"]
        source_count = conn.execute("SELECT COUNT(*) AS count FROM sources").fetchone()["count"]
        pending_count = conn.execute("SELECT COUNT(*) AS count FROM articles WHERE status = 'pending'").fetchone()["count"]
        possible_group_count = conn.execute(
            "SELECT COUNT(*) AS count FROM story_groups WHERE status = 'possible'"
        ).fetchone()["count"]
        last_job = conn.execute("SELECT * FROM jobs ORDER BY id DESC LIMIT 1").fetchone()
        last_job_data = _job_response(conn, last_job, include_items=False) if last_job else None
    return {
        "statuses": {row["status"]: row["count"] for row in status_counts},
        "imported_rows": imported_count,
        "sources": source_count,
        "pending": pending_count,
        "possible_duplicate_groups": possible_group_count,
        "last_job": last_job_data,
        "ai_configured": bool((settings.ai_api_key and settings.ai_model) or (settings.azure_openai_api_key and settings.azure_openai_deployment)),
    }


@app.get("/api/learning")
def learning() -> dict[str, Any]:
    with get_conn() as conn:
        learning_model = load_learning_model(conn)
        status_counts = {
            row["status"]: row["count"]
            for row in conn.execute("SELECT status, COUNT(*) AS count FROM articles GROUP BY status").fetchall()
        }
        imported_count = conn.execute("SELECT COUNT(*) AS count FROM imported_rows").fetchone()["count"]
        feedback_rows = conn.execute(
            """
            SELECT kind, key, accepted_count, rejected_count, weight
            FROM feedback_stats
            ORDER BY ABS(weight) DESC, accepted_count + rejected_count DESC, key
            LIMIT 40
            """
        ).fetchall()
        source_rows = conn.execute(
            """
            SELECT name, url, trust_score, accepted_count, rejected_count, enabled
            FROM sources
            ORDER BY accepted_count + rejected_count DESC, trust_score DESC, name
            LIMIT 18
            """
        ).fetchall()
        keyword_rows = conn.execute(
            """
            SELECT keywords
            FROM articles
            WHERE keywords IS NOT NULL AND TRIM(keywords) <> ''
            ORDER BY updated_at DESC, id DESC
            LIMIT 900
            """
        ).fetchall()
        if not keyword_rows:
            imported_rows = conn.execute(
                "SELECT row_json FROM imported_rows ORDER BY row_order DESC LIMIT 900"
            ).fetchall()
        else:
            imported_rows = []

    keyword_counter: Counter[str] = Counter()
    for row in keyword_rows:
        keyword_counter.update(split_keywords(row["keywords"]))
    for row in imported_rows:
        payload = json_loads(row["row_json"], {})
        keyword_counter.update(split_keywords(payload.get("Palabras_Clave")))

    accepted = int(status_counts.get("accepted", 0))
    rejected = int(status_counts.get("rejected", 0))
    pending = int(status_counts.get("pending", 0))
    historic = int(status_counts.get("historic", 0))
    decisions = accepted + rejected
    positive_signals = sum(1 for row in feedback_rows if float(row["weight"] or 0) > 0)
    negative_signals = sum(1 for row in feedback_rows if float(row["weight"] or 0) < 0)
    active_signals = len(feedback_rows) + len(source_rows) + len(keyword_counter)

    nodes: list[dict[str, Any]] = [
        {
            "id": "core",
            "label": "Motor Araña Web",
            "kind": "core",
            "score": 1,
            "caption": f"{active_signals} senales",
        }
    ]
    edges: list[dict[str, Any]] = []
    top_signals: list[dict[str, Any]] = []

    def add_node(node: dict[str, Any], strength: float) -> None:
        nodes.append(node)
        edges.append(
            {
                "source": "core",
                "target": node["id"],
                "strength": max(0.12, min(1, strength)),
                "kind": node["kind"],
            }
        )

    status_nodes = [
        ("accepted", "Checks verdes", accepted, "positive"),
        ("rejected", "Cruces rojas", rejected, "negative"),
        ("pending", "En revision", pending, "neutral"),
    ]
    max_status = max([accepted, rejected, pending, 1])
    for node_id, label, count, kind in status_nodes:
        add_node(
            {
                "id": f"status-{node_id}",
                "label": label,
                "kind": kind,
                "score": count,
                "caption": str(count),
            },
            count / max_status if count else 0.18,
        )

    for index, row in enumerate(feedback_rows[:12]):
        accepted_count = int(row["accepted_count"] or 0)
        rejected_count = int(row["rejected_count"] or 0)
        total = accepted_count + rejected_count
        weight = float(row["weight"] or 0)
        kind = "positive" if weight > 0.05 else "negative" if weight < -0.05 else "neutral"
        label = str(row["key"])
        add_node(
            {
                "id": f"feedback-{index}",
                "label": label,
                "kind": kind,
                "score": abs(weight),
                "caption": f"{accepted_count}/{rejected_count}",
                "group": row["kind"],
                "weight": weight,
            },
            min(1, 0.25 + abs(weight) * 0.55 + min(total, 20) / 50),
        )
        top_signals.append(
            {
                "type": "medio" if row["kind"] == "media" else "keyword",
                "label": label,
                "score": round((weight + 1) / 2, 3),
                "weight": weight,
                "accepted_count": accepted_count,
                "rejected_count": rejected_count,
                "tone": kind,
            }
        )

    for index, row in enumerate(source_rows[:7]):
        trust_score = float(row["trust_score"] or 0)
        accepted_count = int(row["accepted_count"] or 0)
        rejected_count = int(row["rejected_count"] or 0)
        add_node(
            {
                "id": f"source-{index}",
                "label": row["name"],
                "kind": "source",
                "score": trust_score,
                "caption": f"{round(trust_score * 100)}%",
            },
            max(0.18, trust_score),
        )
        top_signals.append(
            {
                "type": "alerta",
                "label": row["name"],
                "score": round(trust_score, 3),
                "weight": round((trust_score - 0.5) * 2, 3),
                "accepted_count": accepted_count,
                "rejected_count": rejected_count,
                "tone": "positive" if trust_score >= 0.6 else "negative" if trust_score <= 0.4 else "neutral",
            }
        )

    feedback_keys = {normalize_text(row["key"]) for row in feedback_rows}
    keyword_items = [
        (keyword, count)
        for keyword, count in keyword_counter.most_common(14)
        if normalize_text(keyword) not in feedback_keys
    ][:8]
    max_keyword_count = max([count for _, count in keyword_items] + [1])
    for index, (keyword, count) in enumerate(keyword_items):
        score = count / max_keyword_count
        add_node(
            {
                "id": f"keyword-{index}",
                "label": keyword,
                "kind": "keyword",
                "score": score,
                "caption": str(count),
            },
            max(0.16, score),
        )
        top_signals.append(
            {
                "type": "palabra",
                "label": keyword,
                "score": round(score, 3),
                "weight": round(score * 0.35, 3),
                "accepted_count": count,
                "rejected_count": 0,
                "tone": "neutral",
            }
        )

    top_signals.sort(key=lambda item: (abs(float(item["weight"])), float(item["score"])), reverse=True)

    return {
        "summary": {
            "decisions": decisions,
            "accepted": accepted,
            "rejected": rejected,
            "pending": pending,
            "historic": historic,
            "imported_rows": imported_count,
            "active_signals": active_signals,
            "positive_signals": positive_signals,
            "negative_signals": negative_signals,
            "keyword_signals": len(keyword_counter),
        },
        "nodes": nodes,
        "edges": edges,
        "top_signals": top_signals[:16],
        "feedback": [row_to_dict(row) for row in feedback_rows],
        "sources": [row_to_dict(row) for row in source_rows],
        "keywords": [{"keyword": keyword, "count": count} for keyword, count in keyword_counter.most_common(20)],
        "model": model_summary(learning_model),
    }


@app.post("/api/learning/train")
def train_learning() -> dict[str, Any]:
    with get_conn() as conn:
        summary = train_learning_model(conn)
        scored_pending = score_pending_articles(conn)
    return {"model": summary, "scored_pending": scored_pending}


@app.get("/api/learning/model.json")
def download_learning_model() -> FileResponse:
    with get_conn() as conn:
        model = load_learning_model(conn)
        if model is None:
            train_learning_model(conn)
            score_pending_articles(conn)
            model = load_learning_model(conn)
    if model is None:
        raise HTTPException(status_code=404, detail="Modelo local no disponible")
    settings.export_dir.mkdir(parents=True, exist_ok=True)
    output = settings.export_dir / "arana_web_local_learning_model.json"
    output.write_text(json_dumps(model), encoding="utf-8")
    return FileResponse(output, media_type="application/json", filename="arana_web_local_learning_model.json")


@app.get("/api/export.xlsx")
def export_xlsx() -> FileResponse:
    output = settings.export_dir / "arana_web_export.xlsx"
    export_workbook(output, settings.db_path)
    return FileResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        filename="arana_web_export.xlsx",
    )


def _article_with_details(conn, article_id: int, base: dict[str, Any] | None = None) -> dict[str, Any] | None:
    if base is None:
        row = conn.execute("SELECT * FROM articles WHERE id = ?", (article_id,)).fetchone()
        if not row:
            return None
        base = row_to_dict(row)
    details = conn.execute("SELECT * FROM entity_details WHERE article_id = ? ORDER BY id", (article_id,)).fetchall()
    detail_dicts = [row_to_dict(detail) for detail in details]
    base["entity_details"] = detail_dicts
    base["impact_geo"] = _impact_geo(conn, base, detail_dicts)
    base["story_group"] = story_group_for_article(conn, article_id)
    return base


def _impact_geo(conn, article: dict[str, Any], details: list[dict[str, Any]]) -> dict[str, Any] | None:
    for detail in details:
        for field, zoom in (("geo_district", 9), ("geo_province", 6), ("geo_country", 4)):
            coords = _parse_geo_pair(detail.get(field))
            if coords:
                label = detail.get("location") or detail.get("district") or detail.get("province") or detail.get("country")
                return {"lat": coords[0], "lon": coords[1], "zoom": zoom, "label": label or "Ubicacion detectada"}

    country = article.get("country_origin") or next((detail.get("country") for detail in details if detail.get("country")), None)
    if not country:
        return None
    normalized_country = normalize_text(str(country))
    rows = conn.execute("SELECT country_origin, country_full, geo FROM geo_locations").fetchall()
    for row in rows:
        candidates = [row["country_origin"], row["country_full"]]
        if any(candidate and normalize_text(candidate) == normalized_country for candidate in candidates):
            coords = _parse_geo_pair(row["geo"])
            if coords:
                return {"lat": coords[0], "lon": coords[1], "zoom": 4, "label": row["country_origin"]}
    return None


def _parse_geo_pair(value: Any) -> tuple[float, float] | None:
    if not value:
        return None
    parts = [part.strip() for part in str(value).split(",")]
    if len(parts) != 2:
        return None
    try:
        return float(parts[0]), float(parts[1])
    except ValueError:
        return None
