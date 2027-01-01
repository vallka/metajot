import json

import httpx
import pytest

from metajot import catalog
from metajot.catalog import Catalog, convert_models_dev
from metajot.providers import PROVIDERS, provider_for_url
from metajot.usage import ModelPrice


def _entry(**overrides):
    return {
        "modalities": {"input": ["text", "image"], "output": ["text"]},
        "structured_output": True,
        "release_date": "2026-01-01",
        "cost": {"input": 1, "output": 2, "cache_read": 0.1},
        **overrides,
    }


def _raw(**openai_models):
    raw = {
        p.catalog_id: {"models": {"some-model": _entry()}}
        for p in PROVIDERS.values()
        if p.catalog_id
    }
    if openai_models:
        raw["openai"] = {"models": openai_models}
    return raw


def test_bundled_catalog_has_every_default_model():
    bundled = catalog.get_catalog()
    for provider in PROVIDERS.values():
        if provider.catalog_id:
            ids = [m.id for m in bundled.models(provider.id)]
            assert provider.default_model in ids
            assert bundled.price(provider.id, provider.default_model)


def test_convert_models_dev_picks_usable_models():
    models = convert_models_dev(
        _raw(
            good=_entry(),
            old=_entry(status="deprecated"),
            loose=_entry(structured_output=False),
            blind=_entry(modalities={"input": ["text"], "output": ["text"]}),
            unpriced=_entry(cost=None),
        )
    )
    result = Catalog({"providers": models})
    assert [m.id for m in result.models("openai")] == ["good", "unpriced"]
    # Models that aren't offered any more still have a price.
    assert result.price("openai", "old") == ModelPrice(1, 0.1, 2)
    assert result.price("openai", "blind") is None


def test_price_matches_longest_prefix():
    prices = {"gpt-5": 1, "gpt-5-mini": 2, "gpt-5.4": 3}
    result = Catalog(
        {"providers": {"openai": {k: {"price": [v, v, v]} for k, v in prices.items()}}}
    )
    assert result.price("openai", "gpt-5-mini-2025-08-07").input == 2
    assert result.price("openai", "gpt-5-2025-08-07").input == 1
    assert result.price("openai", "gpt-5.4-nano").input == 3
    assert result.price("openai", "gpt-50") is None
    assert result.price("custom", "gpt-5").input == 1
    assert result.price("anthropic", "gpt-5") is None


@pytest.mark.parametrize("raw", [{}, [], {"openai": {"models": {}}}])
def test_convert_models_dev_rejects_unexpected_data(raw):
    with pytest.raises(ValueError):
        convert_models_dev(raw)


def test_update_is_cached(monkeypatch):
    data = {
        "updated": "2999-01-01T00:00:00+00:00",
        "providers": convert_models_dev(_raw(new=_entry())),
    }
    monkeypatch.setattr(catalog, "download_models", lambda: data)
    monkeypatch.setattr(catalog, "list_server_models", lambda url, key: ["llava"])
    assert catalog.update_catalog("ollama", "http://localhost:1/v1/", "") == []

    monkeypatch.setattr(catalog, "_loaded", None)  # as after a restart
    current = catalog.get_catalog()
    assert [m.id for m in current.models("openai")] == ["new"]
    assert [m.id for m in current.models("ollama", "http://localhost:1/v1")] == [
        "llava"
    ]
    assert current.models("ollama", "http://localhost:2/v1") == []


def test_failed_update_keeps_the_current_models(monkeypatch):
    def fail():
        raise httpx.ConnectError("offline")

    before = catalog.get_catalog().data["providers"]
    monkeypatch.setattr(catalog, "download_models", fail)
    errors = catalog.update_catalog("openai", "", "")
    assert len(errors) == 1 and "offline" in errors[0]
    assert catalog.get_catalog().data["providers"] == before


def test_bundled_catalog_replaces_an_older_cache():
    path = catalog.cache_path()
    path.parent.mkdir(parents=True)
    path.write_text(
        json.dumps({"updated": "2020", "providers": {}, "live": {"u": ["m"]}})
    )
    current = catalog.get_catalog()
    assert current.models("openai")
    assert [m.id for m in current.models("custom", "u")] == ["m"]


def test_provider_for_url():
    assert provider_for_url(None) == "openai"
    assert provider_for_url("https://api.anthropic.com/v1/") == "anthropic"
    assert provider_for_url("http://localhost:1234/v1") == "custom"
