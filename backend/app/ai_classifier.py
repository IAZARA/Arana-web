from __future__ import annotations

import json
import math
import re
import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote, urlencode

import httpx

from .config import settings
from .diagnostics import safe_error_message
from .rules import (
    clean_queries,
    detect_country,
    detect_language,
    normalize_text,
    split_keywords,
)
from .scraper import ExtractedArticle


@dataclass(frozen=True)
class AIClientConfig:
    provider: str
    label: str
    url: str
    headers: dict[str, str]
    model: str
    include_model_in_body: bool = True


def classify_article(
    conn: sqlite3.Connection,
    article: ExtractedArticle,
    queries: Iterable[str] | None = None,
) -> dict[str, Any]:
    ai_config = _active_ai_config()
    if ai_config:
        try:
            return _classify_with_ai_provider(conn, article, ai_config, queries=queries)
        except Exception as exc:  # noqa: BLE001 - local fallback keeps the review queue moving.
            local = classify_locally(conn, article, queries=queries)
            warning = safe_error_message(exc, category="ai")
            local["extraction_reason"] = f"{warning} Se aplico la clasificacion local."
            local["classification_warning"] = {"category": "ai", "message": warning}
            return local
    return classify_locally(conn, article, queries=queries)


def _active_ai_config() -> AIClientConfig | None:
    provider = _normalized_provider()
    if provider == "local":
        return None

    if provider == "azure-openai-v1":
        endpoint = settings.azure_openai_endpoint or settings.ai_base_url
        model = settings.azure_openai_deployment or settings.ai_model
        api_key = settings.azure_openai_api_key or settings.ai_api_key
        if not endpoint or not model or not api_key:
            return None
        base_url = _azure_v1_base_url(endpoint)
        return AIClientConfig(
            provider=provider,
            label="Azure OpenAI v1",
            url=f"{base_url}/chat/completions",
            headers=_api_key_headers(api_key, "api-key"),
            model=model,
        )

    if provider == "azure-openai-legacy":
        endpoint = settings.azure_openai_endpoint or settings.ai_base_url
        deployment = settings.azure_openai_deployment or settings.ai_model
        api_key = settings.azure_openai_api_key or settings.ai_api_key
        if not endpoint or not deployment or not api_key:
            return None
        query = urlencode({"api-version": settings.azure_openai_api_version})
        return AIClientConfig(
            provider=provider,
            label="Azure OpenAI legacy",
            url=f"{endpoint.rstrip('/')}/openai/deployments/{quote(deployment)}/chat/completions?{query}",
            headers=_api_key_headers(api_key, "api-key"),
            model=deployment,
            include_model_in_body=False,
        )

    api_key = settings.ai_api_key
    model = settings.ai_model
    base_url = settings.ai_base_url
    if not base_url:
        base_url = "https://api.openai.com/v1"
    if not api_key or not model:
        return None
    return AIClientConfig(
        provider=provider,
        label="OpenAI-compatible",
        url=f"{base_url.rstrip('/')}/chat/completions",
        headers=_api_key_headers(api_key, _generic_header_mode(base_url)),
        model=model,
    )


def _normalized_provider() -> str:
    raw = (settings.ai_provider or "auto").strip().lower()
    aliases = {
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
    provider = aliases.get(raw, raw)
    if provider != "auto":
        return provider
    if settings.azure_openai_endpoint and (settings.azure_openai_deployment or settings.ai_model):
        return "azure-openai-v1"
    if settings.ai_api_key and settings.ai_model:
        return "openai-compatible"
    return "local"


def _azure_v1_base_url(endpoint: str) -> str:
    clean = endpoint.rstrip("/")
    return clean if clean.endswith("/openai/v1") else f"{clean}/openai/v1"


def _generic_header_mode(base_url: str) -> str:
    mode = settings.ai_api_key_header
    if mode in {"authorization", "bearer", "api-key"}:
        return mode
    lowered = base_url.lower()
    return "api-key" if ".openai.azure.com" in lowered or ".services.ai.azure.com" in lowered else "authorization"


def _api_key_headers(api_key: str, mode: str) -> dict[str, str]:
    headers = {"Content-Type": "application/json"}
    if mode == "api-key":
        headers["api-key"] = api_key
    else:
        headers["Authorization"] = f"Bearer {api_key}"
    return headers


def _classify_with_ai_provider(
    conn: sqlite3.Connection,
    article: ExtractedArticle,
    ai_config: AIClientConfig,
    *,
    queries: Iterable[str] | None = None,
) -> dict[str, Any]:
    prompt = _classification_prompt(conn, article, queries=queries)
    payload: dict[str, Any] = {
        "messages": [
            {
                "role": "system",
                "content": "Sos un extractor de datos web. Respondes solamente JSON valido y verificable.",
            },
            {"role": "user", "content": json.dumps(prompt, ensure_ascii=False)},
        ],
        "temperature": settings.ai_temperature,
    }
    if ai_config.include_model_in_body:
        payload["model"] = ai_config.model
    if settings.ai_max_tokens:
        payload["max_tokens"] = settings.ai_max_tokens
    if settings.ai_response_format not in {"", "none", "off", "false"}:
        payload["response_format"] = {"type": settings.ai_response_format}

    with httpx.Client(timeout=float(settings.ai_timeout_seconds)) as client:
        response = client.post(ai_config.url, headers=ai_config.headers, json=payload)
        response.raise_for_status()
        response_payload = response.json()

    content = _message_content(response_payload)
    parsed = _loads_json_object(content)
    return _normalize_classification(conn, article, parsed, ai_config.label, queries=queries)


def _classification_prompt(
    conn: sqlite3.Connection,
    article: ExtractedArticle,
    *,
    queries: Iterable[str] | None = None,
) -> dict[str, Any]:
    active_queries = clean_queries(queries)
    return {
        "task": "Extrae metadatos y entidades verificables de un articulo web sobre cualquier tema.",
        "search_queries": active_queries,
        "rules": [
            "Devuelve solo JSON valido.",
            "Usa exclusivamente informacion presente en el articulo; no inventes datos.",
            "El articulo puede estar en cualquier idioma; usa codigos de idioma breves cuando sea posible.",
            "Si hay varias entidades relevantes, crea un entity_details por entidad.",
            "Una entidad puede ser una persona, organizacion, lugar, producto, tecnologia, evento u otro concepto concreto.",
            "Relaciona la relevancia con las consultas activas; si no hay consultas, identifica el tema dominante.",
            "Usa null cuando un dato no este en el texto.",
            "Relevancia Alta si el tema aparece en titulo o bajada; Media si es central en el cuerpo; Baja si es secundario.",
            "Impacto Alto para alcance amplio; Medio para alcance acotado; Bajo para incidencia limitada.",
        ],
        "expected_schema": {
            "article": {
                "title": "string",
                "description": "string|null",
                "publication_date": "YYYY-MM-DD|null",
                "country_origin": "string|null",
                "continent_code": "AF|AN|AS|EU|NA|OC|SA|null",
                "language": "ISO 639 language code|null",
                "category": "string",
                "relevance": "Alta|Media|Baja",
                "frequency": "Alta|Media|Baja",
                "impact": "Alta|Media|Baja",
                "keywords": "comma separated string",
                "location": "string|null",
            },
            "entity_details": [
                {
                    "entity_type": "string|null",
                    "entity_name": "string|null",
                    "quantity": "number|null",
                    "unit": "string|null",
                    "actor": "string|null",
                    "location": "string|null",
                    "country": "string|null",
                    "province": "string|null",
                    "district": "string|null",
                }
            ],
            "confidence": "number between 0 and 1",
            "reason": "short Spanish explanation",
        },
        "validated_examples": _validated_examples(conn, article),
        "article": {
            "url": article.canonical_url,
            "media": article.media,
            "title": article.title,
            "description": article.description,
            "published": article.published,
            "body_text": article.body_text[:12000],
        },
    }


def _message_content(payload: dict[str, Any]) -> str:
    message = payload["choices"][0]["message"]
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict):
                parts.append(str(item.get("text") or item.get("content") or ""))
            else:
                parts.append(str(item))
        return "\n".join(part for part in parts if part)
    return str(content or "")


def _loads_json_object(content: str) -> dict[str, Any]:
    clean = content.strip()
    if clean.startswith("```"):
        clean = clean.strip("`").strip()
        if clean.lower().startswith("json"):
            clean = clean[4:].strip()
    return json.loads(clean)


def _contains_term(text: str, term: str) -> bool:
    normalized_text = normalize_text(text)
    normalized_term = normalize_text(term).strip("\"'")
    return bool(
        normalized_term
        and re.search(rf"(?<!\w){re.escape(normalized_term)}(?!\w)", normalized_text)
    )


def _find_entity_aliases(conn: sqlite3.Connection, text: str) -> list[dict[str, str]]:
    rows = conn.execute(
        "SELECT entity_type, alias, canonical FROM entity_aliases ORDER BY LENGTH(alias) DESC"
    ).fetchall()
    matches: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for row in rows:
        alias = str(row["alias"] or "").strip()
        entity_type = str(row["entity_type"] or "").strip()
        canonical = str(row["canonical"] or alias).strip()
        key = (entity_type.casefold(), canonical.casefold())
        if alias and key not in seen and _contains_term(text, alias):
            seen.add(key)
            matches.append(
                {
                    "entity_type": entity_type or "Entidad",
                    "entity_name": canonical,
                    "matched_alias": alias,
                }
            )
    return matches


def classify_locally(
    conn: sqlite3.Connection,
    article: ExtractedArticle,
    queries: Iterable[str] | None = None,
) -> dict[str, Any]:
    text = f"{article.title}\n{article.description or ''}\n{article.body_text}"
    active_queries = clean_queries(queries)
    matched_queries = [query for query in active_queries if _contains_term(text, query)]
    aliases = _find_entity_aliases(conn, text)
    geo = detect_country(conn, text)
    language = detect_language(text, article.canonical_url)
    keywords = list(dict.fromkeys([*matched_queries, *(item["matched_alias"] for item in aliases)]))

    details: list[dict[str, Any]] = []
    detail_keys: set[tuple[str, str]] = set()
    for item in aliases:
        key = (item["entity_type"].casefold(), item["entity_name"].casefold())
        detail_keys.add(key)
        details.append(
            {
                "entity_type": item["entity_type"],
                "entity_name": item["entity_name"],
                "quantity": None,
                "unit": None,
                "actor": None,
                "location": None,
                **geo,
            }
        )
    for query in matched_queries:
        key = ("tema", query.casefold())
        if key in detail_keys:
            continue
        detail_keys.add(key)
        details.append(
            {
                "entity_type": "Tema",
                "entity_name": query,
                "quantity": None,
                "unit": None,
                "actor": None,
                "location": None,
                **geo,
            }
        )

    title_match = any(_contains_term(article.title, query) for query in matched_queries)
    relevance = "Alta" if title_match else "Media" if matched_queries or not active_queries else "Baja"
    confidence = min(0.9, 0.48 + len(matched_queries) * 0.1 + len(aliases) * 0.06)
    return {
        "article": {
            "title": article.title,
            "description": article.description,
            "publication_date": article.published,
            "media": article.media,
            "url": article.url,
            "canonical_url": article.canonical_url,
            "country_origin": geo["country_origin"],
            "continent_code": geo["continent_code"],
            "language": language,
            "category": "General",
            "relevance": relevance,
            "frequency": "Media",
            "impact": "Media",
            "keywords": ", ".join(dict.fromkeys(keywords)),
            "location": None,
        },
        "entity_details": details,
        "confidence": round(confidence, 2),
        "reason": "Clasificacion local por coincidencia con consultas, aliases y geografia.",
        "extraction_reason": "Clasificador local por reglas; configura AI_PROVIDER y AI_MODEL para extraccion semantica.",
    }


def _normalized_level(value: Any, fallback: str) -> str:
    levels = {
        "alta": "Alta",
        "alto": "Alta",
        "media": "Media",
        "medio": "Media",
        "baja": "Baja",
        "bajo": "Baja",
    }
    return levels.get(normalize_text(str(value or "")), fallback)


def _normalized_confidence(value: Any, fallback: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return fallback
    if not math.isfinite(number):
        return fallback
    return round(max(0.0, min(1.0, number)), 4)


def _normalized_quantity(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) and number > 0 else None


def _normalized_text_value(value: Any, fallback: str | None = None, max_length: int = 2000) -> str | None:
    if value is None:
        return fallback
    if not isinstance(value, (str, int, float)):
        return fallback
    clean = str(value).strip()
    return clean[:max_length] if clean else fallback


def _normalize_classification(
    conn: sqlite3.Connection,
    article: ExtractedArticle,
    parsed: dict[str, Any],
    source_label: str,
    *,
    queries: Iterable[str] | None = None,
) -> dict[str, Any]:
    local = classify_locally(conn, article, queries=queries)
    parsed = parsed if isinstance(parsed, dict) else {}
    parsed_article = parsed.get("article")
    parsed_article = parsed_article if isinstance(parsed_article, dict) else {}
    article_data = {**local["article"], **{key: value for key, value in parsed_article.items() if value is not None}}
    article_data["media"] = article.media
    article_data["url"] = article.url
    article_data["canonical_url"] = article.canonical_url
    language = str(article_data.get("language") or "").strip().upper()
    if not re.fullmatch(r"[A-Z]{2,3}", language):
        article_data["language"] = detect_language(article.body_text, article.canonical_url)
    else:
        article_data["language"] = language
    if article_data.get("continent_code") not in {"AF", "AN", "AS", "EU", "NA", "OC", "SA", None, ""}:
        article_data["continent_code"] = local["article"].get("continent_code")
    for field in ("relevance", "frequency", "impact"):
        article_data[field] = _normalized_level(article_data.get(field), local["article"][field])
    for field, max_length in (
        ("title", 1000),
        ("description", 4000),
        ("publication_date", 80),
        ("country_origin", 160),
        ("category", 160),
        ("location", 500),
    ):
        article_data[field] = _normalized_text_value(
            article_data.get(field),
            local["article"].get(field),
            max_length,
        )
    raw_keywords = article_data.get("keywords")
    if isinstance(raw_keywords, list):
        article_data["keywords"] = ", ".join(str(item).strip() for item in raw_keywords if str(item).strip())
    elif raw_keywords is None:
        article_data["keywords"] = local["article"].get("keywords") or ""
    else:
        article_data["keywords"] = str(raw_keywords).strip()

    details = parsed.get("entity_details")
    details = details if isinstance(details, list) and details else local["entity_details"]
    normalized_details = []
    fallback_geo = detect_country(conn, article.body_text, article_data.get("country_origin"))
    for detail in details:
        merged = {**fallback_geo, **(detail if isinstance(detail, dict) else {})}
        normalized_details.append(
            {
                "entity_type": _normalized_text_value(merged.get("entity_type"), "Entidad", 200),
                "entity_name": _normalized_text_value(merged.get("entity_name"), "Sin especificar", 500),
                "quantity": _normalized_quantity(merged.get("quantity")),
                "unit": _normalized_text_value(merged.get("unit"), None, 100),
                "actor": _normalized_text_value(merged.get("actor"), None, 300),
                "location": _normalized_text_value(merged.get("location"), None, 500),
                "region": _normalized_text_value(merged.get("region"), fallback_geo.get("region"), 160),
                "sub_region": _normalized_text_value(merged.get("sub_region"), fallback_geo.get("sub_region"), 160),
                "country": _normalized_text_value(
                    merged.get("country") or merged.get("country_origin"), fallback_geo.get("country"), 160
                ),
                "province": _normalized_text_value(merged.get("province"), None, 200),
                "district": _normalized_text_value(merged.get("district"), None, 200),
                "alpha2": _normalized_text_value(merged.get("alpha2"), fallback_geo.get("alpha2"), 8),
                "iso_3166_2": _normalized_text_value(merged.get("iso_3166_2"), fallback_geo.get("iso_3166_2"), 80),
                "geo_country": _normalized_text_value(merged.get("geo_country"), fallback_geo.get("geo_country"), 100),
                "geo_province": _normalized_text_value(merged.get("geo_province"), None, 100),
                "geo_district": _normalized_text_value(merged.get("geo_district"), None, 100),
            }
        )

    return {
        "article": article_data,
        "entity_details": normalized_details,
        "confidence": _normalized_confidence(parsed.get("confidence"), float(local["confidence"])),
        "reason": parsed.get("reason") or "Extraido por modelo de IA.",
        "extraction_reason": parsed.get("reason") or "Extraido por modelo de IA.",
    }


def _validated_examples(conn: sqlite3.Connection, article: ExtractedArticle) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT title, keywords, status, validation_reason
        FROM articles
        WHERE status IN ('accepted', 'rejected')
          AND COALESCE(decision_reason_code, '') <> 'duplicate'
          AND (media = ? OR keywords IS NOT NULL)
        ORDER BY decision_at DESC
        LIMIT 6
        """,
        (article.media,),
    ).fetchall()
    return [
        {
            "title": row["title"],
            "keywords": split_keywords(row["keywords"]),
            "decision": row["status"],
            "reason": row["validation_reason"],
        }
        for row in rows
    ]
