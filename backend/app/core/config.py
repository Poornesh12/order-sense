from functools import lru_cache
from typing import Literal

from pydantic import Field, ValidationError, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

AppEnv = Literal["local", "test", "dev", "prod"]


class Settings(BaseSettings):
    """All configuration comes from environment variables (and `.env` locally)."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore", case_sensitive=False)

    app_env: AppEnv = "local"
    log_level: str = "INFO"

    database_url: str
    database_read_url: str = ""
    test_database_url: str = ""

    jwt_secret: str = Field(repr=False)
    access_token_ttl_min: int = 15
    refresh_token_ttl_days: int = 7

    cors_origins: str = "http://localhost:8000"
    business_timezone: str = "America/New_York"
    seed_on_start: bool = False

    order_horizon_days: int = 14
    outbox_poll_seconds: float = 2.0
    outbox_max_attempts: int = 8

    aws_endpoint_url: str = ""
    aws_region: str = "us-east-1"
    event_bus_name: str = "ordersense-events"

    # Which provider runs the assistant's chat model, and which computes embeddings.
    llm_provider: Literal["gemini", "openrouter"] = "gemini"
    embedding_provider: Literal["gemini", "local"] = "local"
    local_embedding_model: str = "BAAI/bge-base-en-v1.5"  # 768 dims, runs on CPU inside the backend
    embedding_cache_dir: str = "/models"

    openrouter_api_key: str = Field(default="", repr=False)
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    # Probed live 2026-12-24 (one tool-calling request each): nemotron-3.5-super 1.9 s, nemotron-3-ultra
    # 33 s, glm-5.3 timed out at the provider, gemma-4-31b rate-limited upstream.
    openrouter_model: str = "nvidia/nemotron-3.5-super-vl:free"
    # Tried in order when the primary is rate-limited or unavailable (OpenRouter `models` routing).
    openrouter_fallback_models: str = "nvidia/nemotron-3-ultra-550b-a55b:free,z-ai/glm-5.3:free"

    gemini_api_key: str = Field(default="", repr=False)
    gemini_model: str = "gemini-helium"
    gemini_embedding_model: str = "gemini-embedding-2"
    gemini_timeout_s: float = 60.0

    assistant_max_steps: int = 8
    assistant_history_messages: int = 30
    assistant_daily_message_limit: int = 200
    assistant_action_ttl_min: int = 15
    assistant_tool_timeout_s: float = 15.0
    # Unset = the default for the embedding model. Each model has its own similarity scale; measured
    # 2026-12-24 on the seed knowledge base: bge-base on-topic ≥ 0.72, off-topic ≤ 0.62 → 0.68.
    knowledge_min_similarity: float | None = None

    @model_validator(mode="after")
    def _check_secret_strength(self) -> "Settings":
        if self.app_env not in ("local", "test") and len(self.jwt_secret) < 32:
            raise ValueError("JWT_SECRET must be at least 32 characters outside local/test")
        return self

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def reader_url(self) -> str:
        return self.database_read_url or self.database_url

    @property
    def assistant_configured(self) -> bool:
        key = self.openrouter_api_key if self.llm_provider == "openrouter" else self.gemini_api_key
        return bool(key)

    @property
    def assistant_model(self) -> str:
        return self.openrouter_model if self.llm_provider == "openrouter" else self.gemini_model

    @property
    def knowledge_threshold(self) -> float:
        if self.knowledge_min_similarity is not None:
            return self.knowledge_min_similarity
        return 0.68 if self.embedding_provider == "local" else 0.55

    @property
    def embeddings_configured(self) -> bool:
        return self.embedding_provider == "local" or bool(self.gemini_api_key)

    @property
    def cookie_secure(self) -> bool:
        return self.app_env not in ("local", "test")


class ConfigError(RuntimeError):
    pass


@lru_cache
def get_settings() -> Settings:
    try:
        return Settings()  # type: ignore[call-arg]
    except ValidationError as exc:
        problems = ", ".join(
            f"{'.'.join(str(p) for p in e['loc']).upper() or 'settings'}: {e['msg']}" for e in exc.errors()
        )
        raise ConfigError(f"Invalid configuration: {problems}") from None
