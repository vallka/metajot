"""The AI providers offered in Settings. All are called through their
OpenAI-compatible chat completions API, so a provider is mostly a base URL."""

from dataclasses import dataclass, field
from typing import Optional


@dataclass(frozen=True)
class Provider:
    id: str
    name: str
    # Empty for "custom": the user enters it.
    base_url: str = ""
    # Used until the user picks a model; empty if there's no sensible default.
    default_model: str = ""
    # Environment variable that takes priority over the stored API key.
    key_env: Optional[str] = None
    key_url: Optional[str] = None
    key_required: bool = True
    # Provider id in the models.dev catalog. None: the models are listed by
    # asking the server itself, without prices.
    catalog_id: Optional[str] = None
    # Extra headers the provider's model endpoints (/models) need.
    models_headers: dict[str, str] = field(default_factory=dict)


CUSTOM = "custom"
DEFAULT_PROVIDER = "openai"

PROVIDERS: dict[str, Provider] = {
    p.id: p
    for p in (
        Provider(
            id="openai",
            name="OpenAI",
            base_url="https://api.openai.com/v1",
            default_model="gpt-6-luna",
            key_env="OPENAI_API_KEY",
            key_url="https://platform.openai.com/api-keys",
            catalog_id="openai",
        ),
        Provider(
            id="anthropic",
            name="Anthropic",
            base_url="https://api.anthropic.com/v1",
            default_model="claude-haiku-5-5",
            key_env="ANTHROPIC_API_KEY",
            key_url="https://platform.claude.com/keys/api-keys",
            catalog_id="anthropic",
            # Unlike chat completions, /models isn't part of Anthropic's
            # OpenAI compatibility layer: it's the native API.
            models_headers={"anthropic-version": "2026-10-21"},
        ),
        Provider(
            id="google",
            name="Google Gemini",
            base_url="https://generativelanguage.googleapis.com/v1beta/openai",
            default_model="gemini-3.5-flash-lite",
            key_env="GEMINI_API_KEY",
            key_url="https://aistudio.google.com/apikey",
            catalog_id="google",
        ),
        Provider(
            id="mistral",
            name="Mistral",
            base_url="https://api.mistral.ai/v1",
            default_model="mistral-small-latest",
            key_env="MISTRAL_API_KEY",
            key_url="https://console.mistral.ai/api-keys",
            catalog_id="mistral",
        ),
        Provider(
            id="xai",
            name="xAI",
            base_url="https://api.x.ai/v1",
            default_model="grok-4.3",
            key_env="XAI_API_KEY",
            key_url="https://console.x.ai",
            catalog_id="xai",
        ),
        Provider(
            id="openrouter",
            name="OpenRouter",
            base_url="https://openrouter.ai/api/v1",
            default_model="openai/gpt-6-luna",
            key_env="OPENROUTER_API_KEY",
            key_url="https://openrouter.ai/keys",
            catalog_id="openrouter",
        ),
        Provider(
            id="ollama",
            name="Ollama (local)",
            base_url="http://localhost:11434/v1",
            key_required=False,
        ),
        Provider(id=CUSTOM, name="Custom (OpenAI-compatible)", key_required=False),
    )
}


def provider_for_url(base_url: Optional[str]) -> str:
    """The id of the provider with this base URL: OpenAI if it's empty,
    "custom" if it isn't a known one."""
    if not base_url:
        return DEFAULT_PROVIDER
    url = base_url.rstrip("/").lower()
    for provider in PROVIDERS.values():
        if provider.base_url == url:
            return provider.id
    return CUSTOM
