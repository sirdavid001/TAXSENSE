from __future__ import annotations

import json
from functools import cached_property
from functools import lru_cache

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_env: str = Field(default="development", alias="APP_ENV")
    database_url: str = Field(alias="DATABASE_URL")
    auth_mode: str = Field(default="internal_api_key", alias="AUTH_MODE")
    internal_api_key: str = Field(alias="INTERNAL_API_KEY")
    jwt_secret: str = Field(default="", alias="JWT_SECRET")
    jwt_algorithm: str = Field(default="HS256", alias="JWT_ALGORITHM")
    jwt_issuer: str = Field(default="", alias="JWT_ISSUER")
    jwt_audience: str = Field(default="", alias="JWT_AUDIENCE")
    jwt_actor_id_claim: str = Field(default="sub", alias="JWT_ACTOR_ID_CLAIM")
    jwt_roles_claim: str = Field(default="roles", alias="JWT_ROLES_CLAIM")
    log_level: str = Field(default="INFO", alias="LOG_LEVEL")
    redis_url: str = Field(default="redis://localhost:6379/0", alias="REDIS_URL")
    s3_endpoint_url: str = Field(default="", alias="S3_ENDPOINT_URL")
    s3_bucket: str = Field(default="", alias="S3_BUCKET")
    s3_access_key_id: str = Field(default="", alias="S3_ACCESS_KEY_ID")
    s3_secret_access_key: str = Field(default="", alias="S3_SECRET_ACCESS_KEY")
    s3_region: str = Field(default="us-east-1", alias="S3_REGION")
    max_upload_size_mb: int = Field(default=25, alias="MAX_UPLOAD_SIZE_MB")
    max_rows_limit: int = Field(default=50000, alias="MAX_ROWS_LIMIT")
    pdf_text_density_threshold: int = Field(default=75, alias="PDF_TEXT_DENSITY_THRESHOLD")
    job_lock_timeout_minutes: int = Field(default=10, alias="JOB_LOCK_TIMEOUT_MINUTES")
    max_concurrent_classification_chunks_per_worker: int = Field(
        default=2,
        alias="MAX_CONCURRENT_CLASSIFICATION_CHUNKS_PER_WORKER",
    )
    max_export_bundle_size_mb: int = Field(default=50, alias="MAX_EXPORT_BUNDLE_SIZE_MB")
    export_running_stale_timeout_minutes: int = Field(
        default=10,
        alias="EXPORT_RUNNING_STALE_TIMEOUT_MINUTES",
    )
    export_zip_compression_level: int = Field(default=6, alias="EXPORT_ZIP_COMPRESSION_LEVEL")
    internal_actor_roles_json: str = Field(default="", alias="INTERNAL_ACTOR_ROLES_JSON")

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @field_validator("app_env")
    @classmethod
    def normalize_app_env(cls, value: str) -> str:
        normalized = value.strip().lower()
        if not normalized:
            raise ValueError("APP_ENV must not be empty")
        return normalized

    @field_validator("auth_mode")
    @classmethod
    def normalize_auth_mode(cls, value: str) -> str:
        normalized = value.strip().lower()
        if normalized not in {"internal_api_key", "bearer_jwt", "dual"}:
            raise ValueError("AUTH_MODE must be one of internal_api_key, bearer_jwt, or dual")
        return normalized

    @field_validator(
        "database_url",
        "internal_api_key",
        "log_level",
        "jwt_algorithm",
        "jwt_actor_id_claim",
        "jwt_roles_claim",
    )
    @classmethod
    def require_non_empty(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("configuration values must not be empty")
        return normalized

    @field_validator(
        "max_upload_size_mb",
        "max_rows_limit",
        "pdf_text_density_threshold",
        "job_lock_timeout_minutes",
        "max_concurrent_classification_chunks_per_worker",
        "max_export_bundle_size_mb",
        "export_running_stale_timeout_minutes",
        "export_zip_compression_level",
    )
    @classmethod
    def positive_ints(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("integer settings must be positive")
        return value

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    @property
    def requires_external_ingestion_dependencies(self) -> bool:
        return self.app_env not in {"testing"}

    @property
    def bearer_auth_enabled(self) -> bool:
        return self.auth_mode in {"bearer_jwt", "dual"}

    @cached_property
    def internal_actor_roles_map(self) -> dict[str, frozenset[str]]:
        raw = self.internal_actor_roles_json.strip()
        if not raw:
            return {}
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError("INTERNAL_ACTOR_ROLES_JSON must be valid JSON") from exc
        if not isinstance(parsed, dict):
            raise ValueError("INTERNAL_ACTOR_ROLES_JSON must be a JSON object")

        normalized: dict[str, frozenset[str]] = {}
        for actor_id, roles in parsed.items():
            if not isinstance(actor_id, str) or not actor_id.strip():
                raise ValueError("INTERNAL_ACTOR_ROLES_JSON actor IDs must be non-empty strings")
            if not isinstance(roles, list) or not roles:
                raise ValueError("INTERNAL_ACTOR_ROLES_JSON roles must be non-empty arrays")
            normalized_roles: set[str] = set()
            for role in roles:
                if not isinstance(role, str) or not role.strip():
                    raise ValueError("INTERNAL_ACTOR_ROLES_JSON roles must be non-empty strings")
                normalized_roles.add(role.strip().lower())
            normalized[actor_id.strip()] = frozenset(normalized_roles)
        return normalized


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
