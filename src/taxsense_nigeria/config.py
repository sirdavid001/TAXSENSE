from __future__ import annotations

from functools import lru_cache

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_env: str = Field(default="development", alias="APP_ENV")
    database_url: str = Field(alias="DATABASE_URL")
    internal_api_key: str = Field(alias="INTERNAL_API_KEY")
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

    @field_validator("database_url", "internal_api_key", "log_level")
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


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
