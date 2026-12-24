"""Provider presets and resolution of settings into a concrete provider configuration.

Switching provider is one setting (`LLM_PROVIDER` / `EMBEDDING_PROVIDER`). Generic overrides
(`LLM_MODEL`, `LLM_API_KEY`, `LLM_BASE_URL`, `LLM_FALLBACK_MODELS`, `EMBEDDING_MODEL`) win over the
provider-specific ones (`OPENROUTER_MODEL`, `GEMINI_API_KEY`, ...), which win over preset defaults.
"""

from dataclasses import dataclass, field

from app.core.config import Settings, get_settings


class ProviderConfigError(ValueError):
    """The selected provider can't be used as configured (e.g. a required model is not set)."""


# ---------------------------------------------------------------- chat models


@dataclass(frozen=True)
class LLMPreset:
    kind: str  # implementation family: "gemini" | "openai_compat"
    base_url: str | None = None
    key_setting: str | None = None  # Settings attribute holding this provider's key; None = no key needed
    model_setting: str | None = None  # Settings attribute holding this provider's default model
    fallbacks_setting: str | None = None  # only for providers that route fallbacks (OpenRouter)
    headers: dict[str, str] = field(default_factory=dict)


LLM_PRESETS: dict[str, LLMPreset] = {
    "gemini": LLMPreset("gemini", key_setting="gemini_api_key", model_setting="gemini_model"),
    "openrouter": LLMPreset(
        "openai_compat",
        base_url="https://openrouter.ai/api/v1",
        key_setting="openrouter_api_key",
        model_setting="openrouter_model",
        fallbacks_setting="openrouter_fallback_models",
        headers={"X-Title": "OrderSense"},
    ),
    "ollama": LLMPreset("openai_compat", base_url="http://host.docker.internal:11434/v1"),  # local, no key
    "groq": LLMPreset("openai_compat", base_url="https://api.groq.com/openai/v1", key_setting="groq_api_key"),
    "openai": LLMPreset("openai_compat", base_url="https://api.openai.com/v1", key_setting="openai_api_key"),
    # Any other OpenAI-compatible endpoint: set LLM_BASE_URL, LLM_MODEL and (if needed) LLM_API_KEY.
    "openai_compat": LLMPreset("openai_compat"),
}


@dataclass(frozen=True)
class LLMConfig:
    provider: str
    kind: str
    model: str
    api_key: str
    base_url: str | None
    fallbacks: tuple[str, ...]
    headers: dict[str, str]
    timeout_s: float
    needs_key: bool

    @property
    def configured(self) -> bool:
        return bool(self.model) and (bool(self.api_key) or not self.needs_key)

    @property
    def missing(self) -> str | None:
        """Human-readable reason the provider isn't usable, or None."""
        if not self.model:
            return f"LLM_MODEL (no default model for provider {self.provider!r})"
        if self.needs_key and not self.api_key:
            return "LLM_API_KEY" if self.provider == "openai_compat" else f"{self.provider.upper()}_API_KEY"
        return None


def _split(value: str) -> tuple[str, ...]:
    return tuple(v.strip() for v in value.split(",") if v.strip())


def resolve_llm(settings: Settings | None = None) -> LLMConfig:
    s = settings or get_settings()
    preset = LLM_PRESETS[s.llm_provider]
    model = s.llm_model or (getattr(s, preset.model_setting) if preset.model_setting else "")
    api_key = s.llm_api_key or (getattr(s, preset.key_setting) if preset.key_setting else "")
    fallbacks = _split(s.llm_fallback_models) or (
        _split(getattr(s, preset.fallbacks_setting)) if preset.fallbacks_setting else ()
    )
    base_url = s.llm_base_url or (
        s.openrouter_base_url if s.llm_provider == "openrouter" else preset.base_url
    )
    if preset.kind == "openai_compat" and not base_url:
        raise ProviderConfigError(f"LLM_PROVIDER={s.llm_provider} needs LLM_BASE_URL")
    return LLMConfig(
        provider=s.llm_provider,
        kind=preset.kind,
        model=model,
        api_key=api_key,
        base_url=base_url,
        fallbacks=tuple(f for f in fallbacks if f != model),
        headers=dict(preset.headers),
        timeout_s=s.llm_timeout_s,
        needs_key=preset.key_setting is not None
        or (s.llm_provider == "openai_compat" and bool(s.llm_api_key)),
    )


# ---------------------------------------------------------------- embeddings


@dataclass(frozen=True)
class EmbeddingPreset:
    kind: str
    default_model: str
    key_setting: str | None
    # Knowledge-base relevance cutoff. Each model has its own similarity scale; measured 2026-12-24 on
    # the seed knowledge base (bge-base: on-topic ≥ 0.72, off-topic ≤ 0.62).
    min_similarity: float


EMBEDDING_PRESETS: dict[str, EmbeddingPreset] = {
    "local": EmbeddingPreset("local", "BAAI/bge-base-en-v1.5", None, 0.68),
    "gemini": EmbeddingPreset("gemini", "gemini-embedding-2", "gemini_api_key", 0.55),
}


@dataclass(frozen=True)
class EmbeddingConfig:
    provider: str
    kind: str
    model: str
    api_key: str
    cache_dir: str
    min_similarity: float
    needs_key: bool

    @property
    def configured(self) -> bool:
        return bool(self.api_key) or not self.needs_key


def resolve_embeddings(settings: Settings | None = None) -> EmbeddingConfig:
    s = settings or get_settings()
    preset = EMBEDDING_PRESETS[s.embedding_provider]
    provider_model = {"local": s.local_embedding_model, "gemini": s.gemini_embedding_model}[
        s.embedding_provider
    ]
    return EmbeddingConfig(
        provider=s.embedding_provider,
        kind=preset.kind,
        model=s.embedding_model or provider_model or preset.default_model,
        api_key=getattr(s, preset.key_setting) if preset.key_setting else "",
        cache_dir=s.embedding_cache_dir,
        min_similarity=s.knowledge_min_similarity
        if s.knowledge_min_similarity is not None
        else preset.min_similarity,
        needs_key=preset.key_setting is not None,
    )
