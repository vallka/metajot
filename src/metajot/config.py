"""Settings, API key and app state storage.

- The API key lives in the OS credential store (Windows Credential Manager,
  macOS Keychain, Linux Secret Service) via `keyring`, never in a file
  written by MetaJot.
- Other settings live in a per-user config.toml (see user_config_dir()),
  editable via the Settings dialog or by hand.
- UI state (e.g. the last opened folder) lives in state.json next to it.
- A config.toml in the current working directory (the original, pre-GUI
  setup) is still read as a lower-priority fallback, so existing setups keep
  working.

Precedence for each setting: built-in default < ./config.toml < user
config.toml. For the API key: the provider's env var (e.g. OPENAI_API_KEY) >
credential store > config.toml files.

Each AI provider (see providers.py) has its own model, base URL and API key,
so switching between providers loses nothing:

    [ai]
    provider = "anthropic"
    max_image_dimension = 1024
    [ai.providers.openai]
    model = "gpt-6-luna"
    [ai.providers.anthropic]
    model = "claude-haiku-5-5"

The older layout, with model/base_url etc. directly in [ai], is still read -
see _normalize_ai().
"""

import json
import os
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

import keyring
import tomli_w

from metajot.providers import CUSTOM, DEFAULT_PROVIDER, PROVIDERS, provider_for_url
from metajot.usage import ModelPrice

APP_NAME = "MetaJot"
KEYRING_SERVICE = "MetaJot"

# The original project-root config.toml, resolved against the current
# working directory at runtime.
PROJECT_CONFIG_PATH = Path("config.toml")

DEFAULT_MODEL = PROVIDERS[DEFAULT_PROVIDER].default_model
DEFAULT_MAX_IMAGE_DIMENSION = 1024
DEFAULT_PROMPT_PATH = Path(__file__).parent / "data" / "system_prompt.txt"

# The [ai] settings that belong to a provider.
PROVIDER_KEYS = (
    "model",
    "base_url",
    "api_key",
    "input_price",
    "cached_input_price",
    "output_price",
)


def user_config_dir() -> Path:
    """Per-user folder for config.toml and state.json. METAJOT_CONFIG_DIR
    overrides it (used by tests)."""
    if override := os.getenv("METAJOT_CONFIG_DIR"):
        return Path(override)
    if sys.platform == "win32":
        base = os.getenv("LOCALAPPDATA") or Path.home() / "AppData" / "Local"
        return Path(base) / APP_NAME
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / APP_NAME
    base = os.getenv("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base) / APP_NAME.lower()


def user_config_path() -> Path:
    return user_config_dir() / "config.toml"


def state_path() -> Path:
    return user_config_dir() / "state.json"


def default_system_prompt() -> str:
    return DEFAULT_PROMPT_PATH.read_text(encoding="utf-8").strip()


@dataclass
class AIConfig:
    provider: str = DEFAULT_PROVIDER
    model: str = DEFAULT_MODEL
    base_url: str = PROVIDERS[DEFAULT_PROVIDER].base_url
    api_key: Optional[str] = None
    # Where api_key came from: "env", "keyring", "config" or None.
    api_key_source: Optional[str] = None
    max_image_dimension: int = DEFAULT_MAX_IMAGE_DIMENSION
    # USD per 1M tokens from the provider's input_price / output_price (and
    # optional cached_input_price) in config.toml, replacing the price list
    # (catalog.py) for cost estimates.
    price_override: Optional[ModelPrice] = None
    # Every provider's settings from the config files, by provider id.
    providers: dict[str, dict[str, Any]] = field(default_factory=dict)

    def setup_problem(self) -> Optional[str]:
        """What's missing to be able to call the AI, or None."""
        provider = PROVIDERS[self.provider]
        if not self.base_url:
            return "No base URL is set for the AI provider."
        if not self.model:
            return f"No {provider.name} model is selected."
        if provider.key_required and not self.api_key:
            return f"The {provider.name} API key is missing."
        return None


@dataclass
class PromptsConfig:
    system_prompt: str = field(default_factory=default_system_prompt)


@dataclass
class AppConfig:
    ai: AIConfig = field(default_factory=AIConfig)
    prompts: PromptsConfig = field(default_factory=PromptsConfig)


def _read_toml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    with open(path, "rb") as f:
        return tomllib.load(f)


def _keyring_username(provider: str) -> str:
    return f"{provider}_api_key"


def get_stored_api_key(provider: str = DEFAULT_PROVIDER) -> Optional[str]:
    """The provider's API key saved in the OS credential store, if any."""
    try:
        return keyring.get_password(KEYRING_SERVICE, _keyring_username(provider))
    except Exception as e:
        print(f"Warning: Failed to read API key from credential store: {e}")
        return None


def set_stored_api_key(
    api_key: Optional[str], provider: str = DEFAULT_PROVIDER
) -> None:
    """Saves the provider's API key to the OS credential store, or removes it
    if empty. Raises if the credential store is unavailable."""
    username = _keyring_username(provider)
    if api_key:
        keyring.set_password(KEYRING_SERVICE, username, api_key)
        return
    try:
        keyring.delete_password(KEYRING_SERVICE, username)
    except keyring.errors.PasswordDeleteError:
        pass  # nothing stored


def resolve_api_key(
    provider: str, file_key: Optional[str] = None
) -> tuple[Optional[str], Optional[str]]:
    """The provider's (API key, where it came from) - see AIConfig."""
    env = PROVIDERS[provider].key_env
    if env and (env_key := os.getenv(env)):
        return env_key, "env"
    if stored_key := get_stored_api_key(provider):
        return stored_key, "keyring"
    if file_key:
        return file_key, "config"
    return None, None


def _normalize_ai(ai: dict[str, Any], default_provider: str) -> dict[str, Any]:
    """Converts a file's [ai] table to the per-provider layout: settings
    directly in [ai] (the layout before there were providers) are moved to the
    provider they're for - the one given, else told by the base URL."""
    ai = dict(ai)
    flat = {key: ai.pop(key) for key in PROVIDER_KEYS if key in ai}
    provider = str(ai.get("provider") or "").lower()
    if provider and provider not in PROVIDERS:
        print(f"Warning: Unknown AI provider {provider!r} in config.toml")
        provider = CUSTOM
    if not provider and flat.get("base_url"):
        provider = provider_for_url(flat["base_url"])
    if provider:
        ai["provider"] = provider

    providers = {name: dict(p) for name, p in ai.get("providers", {}).items()}
    if flat:
        name = provider or default_provider
        providers[name] = {**flat, **providers.get(name, {})}
    ai["providers"] = providers
    return ai


def _price_override(ai_data: dict[str, Any]) -> Optional[ModelPrice]:
    input_price = ai_data.get("input_price")
    output_price = ai_data.get("output_price")
    if input_price is None or output_price is None:
        return None
    return ModelPrice(
        input=float(input_price),
        cached_input=float(ai_data.get("cached_input_price", input_price)),
        output=float(output_price),
    )


def load_config(
    project_config_path: Path = PROJECT_CONFIG_PATH,
    user_path: Optional[Path] = None,
) -> AppConfig:
    """Loads settings, layering the user config.toml over ./config.toml over
    the built-in defaults, and resolves the API key (see module docstring)."""
    user_path = user_path or user_config_path()
    layers = [_read_toml(project_config_path), _read_toml(user_path)]

    ai_data: dict[str, Any] = {}
    providers: dict[str, dict[str, Any]] = {}
    prompts_data: dict[str, Any] = {}
    for layer in layers:
        ai = _normalize_ai(
            layer.get("ai", {}), ai_data.get("provider", DEFAULT_PROVIDER)
        )
        for name, values in ai.pop("providers").items():
            providers.setdefault(name, {}).update(values)
        ai_data.update(ai)
        prompts_data.update(layer.get("prompts", {}))

    provider = PROVIDERS[ai_data.get("provider", DEFAULT_PROVIDER)]
    own = providers.get(provider.id, {})
    app_config = AppConfig()
    app_config.ai = AIConfig(
        provider=provider.id,
        model=own.get("model") or provider.default_model,
        base_url=own.get("base_url") or provider.base_url,
        max_image_dimension=int(
            ai_data.get("max_image_dimension") or DEFAULT_MAX_IMAGE_DIMENSION
        ),
        price_override=_price_override(own),
        providers=providers,
    )

    key, source = resolve_api_key(provider.id, own.get("api_key"))
    if not key and not any("provider" in layer.get("ai", {}) for layer in layers):
        # Settings from before there were providers: the only key there was
        # is used with whatever base URL is set, until Settings are saved.
        key, source = resolve_api_key(DEFAULT_PROVIDER)
    app_config.ai.api_key, app_config.ai.api_key_source = key, source

    if prompt := (prompts_data.get("system_prompt") or "").strip():
        app_config.prompts.system_prompt = prompt

    return app_config


def save_ai_settings(
    provider: str,
    providers: dict[str, dict[str, str]],
    max_image_dimension: int,
    user_path: Optional[Path] = None,
) -> None:
    """Writes the [ai] settings to the user config.toml, keeping any other
    content already in it (e.g. a [prompts] override). `providers` has the
    model and base_url of each provider to update; an empty value, or the
    provider's standard URL, is left out of the file. API keys are never
    written here - see set_stored_api_key()."""
    user_path = user_path or user_config_path()
    data = _read_toml(user_path)
    default = load_config(user_path=user_path).ai.provider
    ai = _normalize_ai(data.get("ai", {}), default)
    ai["provider"] = provider
    ai["max_image_dimension"] = max_image_dimension
    for name, values in providers.items():
        saved = ai["providers"].setdefault(name, {})
        for key in ("model", "base_url"):
            value = values.get(key)
            if value and not (key == "base_url" and value == PROVIDERS[name].base_url):
                saved[key] = value
            else:
                saved.pop(key, None)
    data["ai"] = ai

    user_path.parent.mkdir(parents=True, exist_ok=True)
    with open(user_path, "wb") as f:
        tomli_w.dump(data, f)


def reload_settings() -> None:
    """Re-reads all settings into the shared `settings` object in place, so
    modules holding a reference to it (e.g. ai.py) see the new values."""
    fresh = load_config()
    settings.ai = fresh.ai
    settings.prompts = fresh.prompts


def load_state() -> dict[str, Any]:
    try:
        return json.loads(state_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_state(**values: Any) -> None:
    """Merges values into state.json (best effort - UI state isn't critical)."""
    state = load_state()
    state.update(values)
    try:
        path = state_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(state, indent=2), encoding="utf-8")
    except OSError as e:
        print(f"Warning: Failed to save app state: {e}")


# Global configuration instance, initialized on import
settings = load_config()
