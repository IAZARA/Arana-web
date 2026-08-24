from __future__ import annotations

from urllib.parse import urlparse

from pydantic import BaseModel, Field, field_validator, model_validator


def _http_url(value: str | None) -> str | None:
    if value is None:
        return None
    clean = value.strip()
    if not clean:
        return ""
    if len(clean) > 2048:
        raise ValueError("la URL supera el maximo de 2048 caracteres")
    parsed = urlparse(clean)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("debe ser una URL http(s) valida")
    if (parsed.hostname or "").lower() in {"169.254.169.254", "metadata.google.internal"}:
        raise ValueError("el host de metadata no esta permitido")
    return clean


class UpdatePayload(BaseModel):
    urls: list[str] = Field(default_factory=list)
    queries: list[str] = Field(default_factory=list)
    limit_per_source: int = Field(default=6, ge=1, le=30)
    max_articles: int = Field(default=35, ge=1, le=120)
    use_news_search: bool = True
    timespan: str = Field(default="7d", pattern=r"^\d{1,3}[dhm]$")

    @field_validator("urls")
    @classmethod
    def validate_urls(cls, values: list[str]) -> list[str]:
        if len(values) > 100:
            raise ValueError("se permiten hasta 100 URLs por actualizacion")
        unique: list[str] = []
        for raw in values:
            clean = _http_url(raw)
            if clean and clean not in unique:
                unique.append(clean)
        return unique

    @field_validator("queries")
    @classmethod
    def validate_queries(cls, values: list[str]) -> list[str]:
        if len(values) > 20:
            raise ValueError("se permiten hasta 20 consultas por actualizacion")
        unique: list[str] = []
        seen: set[str] = set()
        for raw in values:
            clean = " ".join(raw.split())
            if not clean:
                raise ValueError("las consultas no pueden quedar vacias")
            if len(clean) > 200:
                raise ValueError("cada consulta admite hasta 200 caracteres")
            key = clean.casefold()
            if key not in seen:
                seen.add(key)
                unique.append(clean)
        return unique


class DecisionPayload(BaseModel):
    decision: str = Field(max_length=20)
    reviewer: str = Field(default="Validador", min_length=1, max_length=120)
    reason: str | None = Field(default=None, max_length=1000)
    reason_code: str | None = Field(default=None, max_length=80, pattern=r"^[a-z][a-z0-9_-]*$")

    @model_validator(mode="after")
    def require_rejection_reason(self):
        self.decision = self.decision.strip().lower()
        self.reviewer = self.reviewer.strip()
        if not self.reviewer:
            raise ValueError("reviewer no puede quedar vacio")
        if self.decision not in {"accepted", "rejected"}:
            raise ValueError("decision debe ser accepted o rejected")
        if self.decision == "rejected" and not (self.reason or "").strip():
            raise ValueError("el motivo es obligatorio para rechazar")
        if self.reason_code:
            self.reason_code = self.reason_code.strip().lower()
        if self.reason_code == "duplicate" and self.decision != "rejected":
            raise ValueError("duplicate solo puede usarse con una decision rejected")
        if self.reason is not None:
            self.reason = self.reason.strip() or None
        return self


class BulkDecisionPayload(DecisionPayload):
    article_ids: list[int] = Field(min_length=1, max_length=200)

    @model_validator(mode="after")
    def validate_bulk_rejection(self):
        if self.decision != "rejected":
            raise ValueError("la decision por lote solo permite rejected")
        self.article_ids = list(dict.fromkeys(self.article_ids))
        if any(article_id <= 0 for article_id in self.article_ids):
            raise ValueError("article_ids debe contener identificadores positivos")
        return self


class StoryGroupConfirmPayload(BaseModel):
    reviewer: str = Field(default="Validador", min_length=1, max_length=120)
    reason: str = Field(
        default="Copia confirmada de otra version de la misma noticia",
        min_length=1,
        max_length=1000,
    )

    @model_validator(mode="after")
    def normalize_fields(self):
        self.reviewer = self.reviewer.strip()
        self.reason = self.reason.strip()
        if not self.reviewer or not self.reason:
            raise ValueError("reviewer y reason no pueden quedar vacios")
        return self


class SourcePayload(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    url: str = Field(max_length=2048)
    enabled: bool = True
    trust_score: float = Field(default=0.5, ge=0, le=1)

    @field_validator("url")
    @classmethod
    def validate_url(cls, value: str) -> str:
        clean = _http_url(value)
        if not clean:
            raise ValueError("la URL es obligatoria")
        return clean

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        clean = value.strip()
        if not clean:
            raise ValueError("el nombre es obligatorio")
        return clean


class AiConfigPayload(BaseModel):
    ai_provider: str | None = Field(default=None, max_length=80)
    ai_base_url: str | None = Field(default=None, max_length=2048)
    ai_model: str | None = Field(default=None, max_length=500)
    ai_api_key: str | None = Field(default=None, max_length=20000)
    ai_api_key_header: str | None = Field(default=None, max_length=80)
    ai_response_format: str | None = Field(default=None, max_length=80)
    ai_temperature: float | None = Field(default=None, ge=0, le=2)
    ai_timeout_seconds: int | None = Field(default=None, ge=5, le=180)
    ai_max_tokens: int | None = Field(default=None, ge=1, le=16000)
    azure_openai_endpoint: str | None = Field(default=None, max_length=2048)
    azure_openai_deployment: str | None = Field(default=None, max_length=500)
    azure_openai_api_key: str | None = Field(default=None, max_length=20000)
    azure_openai_api_version: str | None = Field(default=None, max_length=100)

    @field_validator("ai_base_url", "azure_openai_endpoint")
    @classmethod
    def validate_endpoint(cls, value: str | None) -> str | None:
        return _http_url(value)


class ArticlePatch(BaseModel):
    title: str | None = Field(default=None, max_length=1000)
    description: str | None = Field(default=None, max_length=10000)
    publication_date: str | None = Field(default=None, max_length=40)
    media: str | None = Field(default=None, max_length=500)
    url: str | None = Field(default=None, max_length=2048)
    country_origin: str | None = Field(default=None, max_length=200)
    continent_code: str | None = Field(default=None, max_length=20)
    language: str | None = Field(default=None, max_length=20)
    category: str | None = Field(default=None, max_length=100)
    relevance: str | None = Field(default=None, max_length=100)
    frequency: str | None = Field(default=None, max_length=100)
    impact: str | None = Field(default=None, max_length=100)
    keywords: str | None = Field(default=None, max_length=5000)
    location: str | None = Field(default=None, max_length=2000)

    @field_validator("title")
    @classmethod
    def validate_title(cls, value: str | None) -> str | None:
        if value is None:
            return None
        clean = value.strip()
        if not clean:
            raise ValueError("el titulo no puede quedar vacio")
        return clean

    @field_validator("url")
    @classmethod
    def validate_article_url(cls, value: str | None) -> str | None:
        return _http_url(value)


class DetailPatch(BaseModel):
    entity_type: str | None = Field(default=None, max_length=200)
    entity_name: str | None = Field(default=None, max_length=500)
    quantity: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    unit: str | None = Field(default=None, max_length=100)
    actor: str | None = Field(default=None, max_length=1000)
    location: str | None = Field(default=None, max_length=2000)
    country: str | None = Field(default=None, max_length=500)
    province: str | None = Field(default=None, max_length=500)
    district: str | None = Field(default=None, max_length=500)
