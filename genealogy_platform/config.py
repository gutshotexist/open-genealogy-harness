from __future__ import annotations

from functools import lru_cache

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="GENEALOGY_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    environment: str = Field(default="development", alias="GENEALOGY_ENV")
    database_url: str = "sqlite+pysqlite:///data/platform.sqlite3"
    jwt_secret: str = "development-only-change-me"
    jwt_ttl_minutes: int = 480
    bootstrap_token: str = "development-bootstrap-token"
    allowed_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    auto_create_schema: bool = False

    deepseek_api_key: str | None = Field(default=None, alias="DEEPSEEK_API_KEY")
    deepseek_base_url: str = Field(
        default="https://api.deepseek.com", alias="DEEPSEEK_BASE_URL"
    )
    deepseek_model: str = Field(
        default="deepseek-v4-flash", alias="DEEPSEEK_MODEL"
    )
    deepseek_timeout_seconds: float = 120.0

    @field_validator("deepseek_model")
    @classmethod
    def validate_deepseek_model(cls, value: str) -> str:
        if value not in {"deepseek-v4-flash", "deepseek-v4-pro"}:
            raise ValueError("Unsupported DeepSeek V4 model id")
        return value

    @model_validator(mode="after")
    def reject_development_secrets_in_production(self) -> "Settings":
        if self.environment.casefold() == "production":
            if len(self.jwt_secret) < 32 or "development" in self.jwt_secret:
                raise ValueError("Production GENEALOGY_JWT_SECRET is too weak")
            if len(self.bootstrap_token) < 24 or "development" in self.bootstrap_token:
                raise ValueError("Production bootstrap token is too weak")
            if not self.database_url.startswith("postgresql"):
                raise ValueError("Production requires PostgreSQL")
        return self

    @property
    def cors_origins(self) -> list[str]:
        return [item.strip() for item in self.allowed_origins.split(",") if item.strip()]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
