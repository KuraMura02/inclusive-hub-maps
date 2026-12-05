"""Configuration loaded from environment variables (never hard-coded secrets)."""

from __future__ import annotations

from functools import lru_cache

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "Inclusive Hub Maps"
    environment: str = "development"
    debug: bool = False

    # --- Google Gemini API ---
    # Key is read ONLY from the environment. It is never logged or returned.
    gemini_api_key: str | None = None
    google_api_key: str | None = None  # accepted fallback alias
    gemini_model: str = "gemini-3.5-flash-lite"
    gemini_api_base: str = "https://generativelanguage.googleapis.com/v1beta"
    gemini_timeout_seconds: float = 60.0
    gemini_max_retries: int = 2
    gemini_temperature: float = 0.1

    # --- Upload limits ---
    max_file_size_bytes: int = 10 * 1024 * 1024  # 10 MB
    max_image_dimension: int = 2048  # px after downscale
    max_images_per_request: int = 10
    allowed_image_types: str = "image/jpeg,image/png,image/webp"

    # --- Safe photo storage ---
    photo_storage_dir: str = "./storage/uploads"
    store_processed_photos: bool = True

    # --- Persistence (PostgreSQL in production; SQLite for local dev) ---
    database_url: str = "sqlite:///./inclusive_hub.db"

    # --- Rate limiting ---
    rate_limit_per_minute: int = 30
    rate_limit_analyze_per_minute: int = 10

    # --- Optional service-to-service auth between main site and this service ---
    service_token: str | None = None  # header X-Service-Token

    # --- CORS ---
    cors_origins: str = "*"

    @field_validator("database_url")
    @classmethod
    def _driver(cls, v: str) -> str:
        """postgres:// URLs from hosting providers need the shipped psycopg (v3) driver."""
        for prefix in ("postgresql://", "postgres://"):
            if v.startswith(prefix):
                return "postgresql+psycopg://" + v[len(prefix):]
        return v

    @property
    def effective_gemini_api_key(self) -> str | None:
        key = self.gemini_api_key or self.google_api_key
        return key.strip() if key and key.strip() else None

    @property
    def allowed_types_list(self) -> list[str]:
        return [t.strip().lower() for t in self.allowed_image_types.split(",") if t.strip()]

    @property
    def cors_origins_list(self) -> list[str]:
        return [o.strip().rstrip("/") for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
