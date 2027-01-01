"""The list of AI models and their prices.

A snapshot ships in data/models.json (regenerate it with
scripts/update_models.py). "Update models and prices" in Settings downloads a
fresh one from models.dev - an open model database - into models.json in the
user config folder; whichever of the two is newer is used. This never touches
the user's settings: a selected model that left the list stays selected.
"""

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import httpx

from metajot.config import user_config_dir
from metajot.providers import PROVIDERS
from metajot.usage import ModelPrice

CATALOG_URL = "https://models.dev/api.json"
BUNDLED_PATH = Path(__file__).parent / "data" / "models.json"
TIMEOUT_SECONDS = 30


@dataclass(frozen=True)
class ModelInfo:
    id: str
    price: Optional[ModelPrice] = None
    released: str = ""
    # Known (so its price is too) but not offered: deprecated, or unable to
    # return the structured output MetaJot needs.
    hidden: bool = False


def cache_path() -> Path:
    return user_config_dir() / "models.json"


def _read(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


class Catalog:
    def __init__(self, data: dict[str, Any]):
        self.data = data

    @property
    def updated(self) -> str:
        """Date of the prices, e.g. "2027-01-01"."""
        return self.data.get("updated", "")[:10]

    def _models(self, provider_id: str) -> list[ModelInfo]:
        return [
            ModelInfo(
                id=model_id,
                price=ModelPrice(*m["price"]) if m.get("price") else None,
                released=m.get("released", ""),
                hidden=m.get("hidden", False),
            )
            for model_id, m in self.data.get("providers", {})
            .get(provider_id, {})
            .items()
        ]

    def models(self, provider_id: str, base_url: str = "") -> list[ModelInfo]:
        """The models to offer, newest first. For a provider that isn't in
        the catalog, those its server listed at the last update."""
        provider = PROVIDERS[provider_id]
        if not provider.catalog_id:
            live = self.data.get("live", {}).get(base_url.rstrip("/"), [])
            return [ModelInfo(id=model_id) for model_id in live]
        offered = [m for m in self._models(provider_id) if not m.hidden]
        offered.sort(key=lambda m: m.id)
        offered.sort(key=lambda m: m.released, reverse=True)
        return offered

    def price(self, provider_id: str, model: str) -> Optional[ModelPrice]:
        """Matched by longest prefix, so a dated snapshot like
        "gpt-4o-2026-01-01" uses its base model's price."""
        # A custom endpoint is often a proxy serving OpenAI's models.
        source = "openai" if provider_id == "custom" else provider_id
        model = model.lower()
        matches = [
            m
            for m in self._models(source)
            if model == m.id.lower() or model.startswith(m.id.lower() + "-")
        ]
        return max(matches, key=lambda m: len(m.id)).price if matches else None


_loaded: Optional[Catalog] = None


def load_catalog() -> Catalog:
    cached, bundled = _read(cache_path()), _read(BUNDLED_PATH)
    if cached.get("updated", "") > bundled.get("updated", ""):
        return Catalog(cached)
    # An app upgrade can bring newer prices; the servers' lists are only ever
    # in the cache.
    return Catalog({**bundled, "live": cached.get("live", {})})


def get_catalog() -> Catalog:
    """The current catalog, read from disk once."""
    global _loaded
    if _loaded is None:
        _loaded = load_catalog()
    return _loaded


def price_for_model(provider_id: str, model: str) -> Optional[ModelPrice]:
    return get_catalog().price(provider_id, model)


def _convert_model(provider_id: str, model_id: str, raw: dict) -> Optional[dict]:
    """A models.dev entry in our format, or None if the model can't look at
    a photo and answer in text."""
    modalities = raw.get("modalities", {})
    if "image" not in modalities.get("input", []) or modalities.get("output") != [
        "text"
    ]:
        return None
    model: dict[str, Any] = {"released": raw.get("release_date", "")}
    cost = raw.get("cost") or {}
    if cost.get("input") is not None and cost.get("output") is not None:
        cached = cost.get("cache_read")
        model["price"] = [
            cost["input"],
            cost["input"] if cached is None else cached,
            cost["output"],
        ]
    if (
        raw.get("status") == "deprecated"
        or not raw.get("structured_output")
        # OpenAI's pro models don't support chat completions.
        or (provider_id == "openai" and model_id.endswith("-pro"))
    ):
        model["hidden"] = True
    return model


def convert_models_dev(raw: dict[str, Any]) -> dict[str, dict[str, dict]]:
    """Picks our providers' usable models out of models.dev's api.json.
    Raises ValueError if the data doesn't look right, so a changed format
    can't replace a working list with an empty one."""
    result = {}
    for provider in PROVIDERS.values():
        if not provider.catalog_id:
            continue
        try:
            entries = raw[provider.catalog_id]["models"]
            models = {
                model_id: model
                for model_id, entry in entries.items()
                if (model := _convert_model(provider.id, model_id, entry))
            }
        except (KeyError, TypeError, AttributeError) as e:
            raise ValueError(f"unexpected data for {provider.name}") from e
        if not models:
            raise ValueError(f"no models for {provider.name}")
        result[provider.id] = models
    return result


def download_models() -> dict[str, Any]:
    response = httpx.get(CATALOG_URL, timeout=TIMEOUT_SECONDS, follow_redirects=True)
    response.raise_for_status()
    return {
        "updated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "providers": convert_models_dev(response.json()),
    }


def list_server_models(base_url: str, api_key: str) -> list[str]:
    """Asks an OpenAI-compatible server which models it has."""
    from openai import OpenAI

    client = OpenAI(
        api_key=api_key or "none",
        base_url=base_url,
        timeout=TIMEOUT_SECONDS,
        max_retries=0,
    )
    return sorted(m.id.removeprefix("models/") for m in client.models.list())


def update_catalog(provider_id: str, base_url: str, api_key: str) -> list[str]:
    """Downloads fresh models and prices, and for a provider that isn't in
    the catalog, its server's own model list. Keeps whatever part couldn't be
    updated; returns the error messages (empty if all went well)."""
    global _loaded
    data = dict(load_catalog().data)
    errors = []
    try:
        data.update(download_models())
    except (httpx.HTTPError, ValueError) as e:
        errors.append(f"Could not download prices: {e}")

    if not PROVIDERS[provider_id].catalog_id and base_url:
        url = base_url.rstrip("/")
        try:
            models = list_server_models(url, api_key)
            data["live"] = {**data.get("live", {}), url: models}
        except Exception as e:
            errors.append(f"Could not list the models at {url}: {e}")

    _loaded = Catalog(data)
    try:
        path = cache_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(data), encoding="utf-8")
        temp.replace(path)
    except OSError as e:
        errors.append(f"Could not save the model list: {e}")
    return errors
