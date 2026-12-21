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

    gemini_api_key: str = Field(default="", repr=False)
    gemini_model: str = "gemini-helium"
    gemini_embedding_model: str = "gemini-embedding-2"
    gemini_timeout_s: float = 60.0

    assistant_max_steps: int = 8
    assistant_history_messages: int = 30
    assistant_daily_message_limit: int = 200
    assistant_action_ttl_min: int = 15
    assistant_tool_timeout_s: float = 15.0
    knowledge_min_similarity: float = 0.55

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
        return bool(self.gemini_api_key)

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
