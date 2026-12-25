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
    inbound_queue_name: str = "ordersense-inbound"  # spec 05: ProductAvailabilityChanged from production

    # ---- Model providers (see app/agent/providers). Switch with one setting; the generic LLM_* /
    # EMBEDDING_* overrides win over provider-specific ones, which win over preset defaults.
    llm_provider: Literal["gemini", "openrouter", "ollama", "groq", "openai", "openai_compat"] = "gemini"
    llm_model: str = ""
    llm_api_key: str = Field(default="", repr=False)
    llm_base_url: str = ""
    llm_fallback_models: str = ""
    llm_timeout_s: float = 60.0

    embedding_provider: Literal["local", "gemini"] = "local"
    embedding_model: str = ""
    embedding_cache_dir: str = "/models"
    local_embedding_model: str = ""  # legacy alias of EMBEDDING_MODEL for the local provider

    openrouter_api_key: str = Field(default="", repr=False)
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    # Probed live 2026-12-24 (one tool-calling request each): nemotron-3.5-super 1.9 s, nemotron-3-ultra
    # 33 s, glm-5.3 timed out at the provider, gemma-4-31b rate-limited upstream.
    openrouter_model: str = "nvidia/nemotron-3.5-super-vl:free"
    openrouter_fallback_models: str = "nvidia/nemotron-3-ultra-550b-a55b:free,z-ai/glm-5.3:free"

    gemini_api_key: str = Field(default="", repr=False)
    gemini_model: str = "gemini-helium"
    gemini_embedding_model: str = "gemini-embedding-2"

    groq_api_key: str = Field(default="", repr=False)
    openai_api_key: str = Field(default="", repr=False)

    assistant_max_steps: int = 8
    assistant_history_messages: int = 30
    assistant_daily_message_limit: int = 200
    assistant_action_ttl_min: int = 15
    assistant_tool_timeout_s: float = 15.0
    # Spec 04: token budgets, tracing and content capture.
    assistant_turn_token_budget: int = 60_000
    assistant_daily_token_limit: int = 1_000_000
    assistant_trace_content: bool | None = None  # unset = on in APP_ENV=local only
    otel_exporter_otlp_endpoint: str = ""
    otel_service_name: str = "ordersense-api"
    # Spec 05: sub-agents and Autopilot.
    assistant_subagent_concurrency: int = 4
    autopilot_enabled: bool = True  # global kill switch
    autopilot_max_steps: int = 6
    autopilot_turn_token_budget: int = 80_000
    autopilot_scan_minutes: int = 15
    # MCP server (spec 05): Host headers accepted at /mcp (DNS-rebinding protection) and the web app URL
    # that confirmation links point to.
    mcp_allowed_hosts: str = "localhost:8080,127.0.0.1:8080,backend:8080,testserver"
    web_app_url: str = "http://localhost:8000"
    knowledge_min_similarity: float | None = None  # unset = the embedding preset's measured cutoff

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
