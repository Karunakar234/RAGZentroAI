"""Typed configuration loaded from environment variables (prefix RAGZ_)."""

import base64
import binascii
from functools import lru_cache
from typing import Literal
from uuid import UUID

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_ORGANIZATION_ID = UUID("00000000-0000-0000-0000-000000000001")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="RAGZ_", env_file=".env", extra="ignore")

    environment: Literal["development", "test", "production"] = "development"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    # SecretStr keeps credentials out of repr(), logs and error messages.
    database_url: SecretStr = SecretStr("postgresql://ragzentro:ragzentro@localhost:5432/ragzentro")
    database_pool_max_size: int = Field(default=10, ge=1, le=100)
    ollama_base_url: str = "http://localhost:11434"

    # Shared secret the api-gateway sends in `X-Internal-Token`. Required in production.
    internal_api_token: SecretStr | None = None

    # 32-byte key (base64) for AES-256-GCM encryption of provider API keys at rest.
    # Generate: python -c "import os,base64;print(base64.b64encode(os.urandom(32)).decode())"
    secrets_key: SecretStr | None = None

    # SSRF policy for user-supplied provider URLs. Private/loopback addresses are needed for
    # local LLM servers (Ollama, LM Studio) in development, and are refused in production
    # unless explicitly allowed. Link-local/cloud-metadata addresses are always refused.
    allow_private_provider_urls: bool | None = None

    # ---- ingestion (v0.3)
    storage_dir: str = "./data/storage"  # original uploads; a Docker volume in compose
    max_upload_mb: int = Field(default=50, ge=1, le=2048)
    ingestion_workers: int = Field(default=2, ge=0, le=32)  # 0 disables the background worker
    workflow_workers: int = Field(default=1, ge=0, le=16)  # v0.16; 0 disables background workflow execution
    workflow_stale_seconds: int = Field(default=300, ge=30, le=3600)
    eval_workers: int = Field(default=1, ge=0, le=8)  # v0.17; 0 disables background experiments
    eval_stale_seconds: int = Field(default=300, ge=30, le=3600)
    ingestion_poll_seconds: float = Field(default=1.0, gt=0, le=60)
    ingestion_stale_seconds: int = Field(default=300, ge=30, le=86_400)
    ingestion_backoff_seconds: float = Field(default=30.0, ge=0, le=3600)
    ingestion_max_attempts: int = Field(default=3, ge=1, le=10)
    extraction_timeout_seconds: float = Field(default=120.0, gt=0, le=3600)
    embed_batch_size: int = Field(default=32, ge=1, le=256)
    # v0.9 knowledge graph: extraction calls per document in parallel, and chunks per document extracted
    graph_extraction_concurrency: int = Field(default=4, ge=1, le=32)
    graph_max_chunks: int = Field(default=200, ge=1, le=5000)
    # optional Neo4j mirror for graph traversal (HTTP Query API, Neo4j 5.19+);
    # PostgreSQL stays the source of truth
    neo4j_url: str | None = None
    neo4j_user: str = "neo4j"
    neo4j_password: SecretStr | None = None
    neo4j_database: str = "neo4j"

    # ---- corrective RAG (v0.7)
    web_search_url: str | None = None  # SearXNG base URL; web fallback stays off when unset

    # ---- memory (v0.13)
    memory_retention_days: int = Field(default=365, ge=1, le=3650)  # unused memories are deleted after this
    memory_recall_k: int = Field(default=5, ge=0, le=20)
    memory_recall_chars: int = Field(default=1500, ge=0, le=8000)

    # ---- connectors & MCP (v0.12)
    # Local (stdio) MCP servers tenants may enable, chosen by key. JSON, set by the OPERATOR only, e.g.
    # {"files": {"command": ["npx", "-y", "@modelcontextprotocol/server-filesystem", "/srv/share"],
    #            "description": "Shared drive (read)", "env": {}}}
    mcp_stdio_servers: str | None = None
    mcp_tool_timeout_seconds: float = Field(default=30.0, gt=0, le=300)
    mcp_max_tools_per_run: int = Field(default=40, ge=0, le=200)
    # Folders the "folder" connector may read (JSON list of absolute paths); off when unset.
    connector_folder_roots: str | None = None
    github_api_url: str = "https://api.github.com"
    connector_max_items: int = Field(default=500, ge=1, le=10_000)
    connector_max_item_mb: int = Field(default=10, ge=1, le=50)

    health_check_timeout_seconds: float = Field(default=2.0, gt=0, le=30)
    llm_connect_timeout_seconds: float = Field(default=5.0, gt=0, le=60)
    llm_read_timeout_seconds: float = Field(default=120.0, gt=0, le=900)
    # Time allowed for a provider to produce its FIRST token before we fall back to the next model.
    llm_first_token_timeout_seconds: float = Field(default=60.0, gt=0, le=600)
    model_list_cache_seconds: float = Field(default=60.0, ge=0, le=3600)

    @field_validator(
        "internal_api_token",
        "secrets_key",
        "web_search_url",
        "neo4j_url",
        "neo4j_password",
        "mcp_stdio_servers",
        "connector_folder_roots",
        mode="before",
    )
    @classmethod
    def _blank_is_unset(cls, v: object) -> object:
        # Docker Compose passes unset variables as "" (e.g. ${RAGZ_INTERNAL_API_TOKEN:-}). An empty
        # secret must mean "not configured", not "configured as empty".
        if v is None or (isinstance(v, str) and not v.strip()):
            return None
        return v

    @property
    def private_provider_urls_allowed(self) -> bool:
        if self.allow_private_provider_urls is not None:
            return self.allow_private_provider_urls
        return self.environment != "production"

    def secrets_key_bytes(self) -> bytes | None:
        if self.secrets_key is None:
            return None
        try:
            raw = base64.b64decode(self.secrets_key.get_secret_value(), validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValueError("RAGZ_SECRETS_KEY must be base64") from exc
        if len(raw) != 32:
            raise ValueError("RAGZ_SECRETS_KEY must decode to exactly 32 bytes")
        return raw

    def validate_for_runtime(self) -> None:
        """Fail fast on insecure or invalid configuration."""
        self.secrets_key_bytes()  # raises on a malformed key in any environment
        if self.environment == "production":
            token = self.internal_api_token.get_secret_value() if self.internal_api_token else ""
            if len(token) < 32:
                raise ValueError("RAGZ_INTERNAL_API_TOKEN must be set (>= 32 chars) in production")
            if self.secrets_key is None:
                raise ValueError("RAGZ_SECRETS_KEY must be set in production")


@lru_cache
def get_settings() -> Settings:
    return Settings()
