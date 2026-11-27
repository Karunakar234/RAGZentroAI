"""Typed configuration loaded from environment variables (prefix RAGZ_)."""

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="RAGZ_", env_file=".env", extra="ignore")

    environment: Literal["development", "test", "production"] = "development"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    # SecretStr keeps credentials out of repr(), logs and error messages.
    database_url: SecretStr = SecretStr("postgresql://ragzentro:ragzentro@localhost:5432/ragzentro")
    ollama_base_url: str = "http://localhost:11434"

    # Shared secret the api-gateway sends in `X-Internal-Token`. Required in production.
    internal_api_token: SecretStr | None = None

    health_check_timeout_seconds: float = Field(default=2.0, gt=0, le=30)

    def validate_for_runtime(self) -> None:
        """Fail fast on insecure production configuration."""
        if self.environment == "production":
            token = self.internal_api_token.get_secret_value() if self.internal_api_token else ""
            if len(token) < 32:
                raise ValueError("RAGZ_INTERNAL_API_TOKEN must be set (>= 32 chars) in production")


@lru_cache
def get_settings() -> Settings:
    return Settings()
