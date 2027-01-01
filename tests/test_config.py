from metajot import config
from metajot.config import AppConfig


def test_config_loads_defaults():
    config_ = AppConfig()
    assert config_.ai.model == config.DEFAULT_MODEL
    # The default prompt ships with the package, not just in config.toml.
    assert "stock photography" in config_.prompts.system_prompt


def test_load_config_without_any_files_uses_defaults():
    loaded = config.load_config()
    assert loaded.ai.model == config.DEFAULT_MODEL
    assert loaded.ai.api_key is None
    assert loaded.prompts.system_prompt == config.default_system_prompt()


def test_config_in_working_directory_is_ignored(isolated):
    # It used to be read, so an old copy of the prompt there silently
    # replaced the built-in one.
    (isolated / "config.toml").write_text(
        '[ai]\nmodel = "m"\napi_key = "k"\n[prompts]\nsystem_prompt = "Old"\n'
    )
    loaded = config.load_config()
    assert loaded.ai.model == config.DEFAULT_MODEL
    assert loaded.ai.api_key is None
    assert loaded.prompts.system_prompt == config.default_system_prompt()


def test_save_ai_settings_keeps_other_sections(isolated):
    user_path = config.user_config_path()
    user_path.parent.mkdir(parents=True)
    user_path.write_text('[prompts]\nsystem_prompt = "Custom prompt"\n')

    config.save_ai_settings(
        "custom",
        {"custom": {"model": "m", "base_url": "http://localhost:1234/v1"}},
        512,
    )

    loaded = config.load_config()
    assert loaded.prompts.system_prompt == "Custom prompt"
    assert loaded.ai.base_url == "http://localhost:1234/v1"
    assert "api_key" not in user_path.read_text()


def test_api_key_precedence(monkeypatch):
    _write_user_config('[ai]\napi_key = "file-key"\n')
    assert config.load_config().ai.api_key_source == "config"

    config.set_stored_api_key("stored-key")
    loaded = config.load_config()
    assert (loaded.ai.api_key, loaded.ai.api_key_source) == ("stored-key", "keyring")

    monkeypatch.setenv("OPENAI_API_KEY", "env-key")
    loaded = config.load_config()
    assert (loaded.ai.api_key, loaded.ai.api_key_source) == ("env-key", "env")


def test_clearing_stored_api_key():
    config.set_stored_api_key("stored-key")
    config.set_stored_api_key(None)
    assert config.get_stored_api_key() is None
    config.set_stored_api_key(None)  # clearing twice is fine


def test_state_round_trip():
    assert config.load_state() == {}
    config.save_state(recent_folders=["a"])
    config.save_state(other=1)
    assert config.load_state() == {"recent_folders": ["a"], "other": 1}


def test_each_provider_keeps_its_model_and_key():
    config.set_stored_api_key("openai-key", "openai")
    config.set_stored_api_key("anthropic-key", "anthropic")
    config.save_ai_settings("openai", {"openai": {"model": "gpt-x"}}, 1024)
    config.save_ai_settings("anthropic", {"anthropic": {"model": "claude-x"}}, 1024)
    ai = config.load_config().ai
    assert (ai.provider, ai.model, ai.api_key) == (
        "anthropic",
        "claude-x",
        "anthropic-key",
    )
    assert ai.base_url == "https://api.anthropic.com/v1"

    config.save_ai_settings("openai", {}, 1024)
    ai = config.load_config().ai
    assert (ai.provider, ai.model, ai.api_key) == ("openai", "gpt-x", "openai-key")


def test_key_is_not_used_for_another_provider(monkeypatch):
    config.set_stored_api_key("openai-key", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "env-key")
    for provider in ("anthropic", "custom"):
        config.save_ai_settings(provider, {}, 1024)
        assert config.load_config().ai.api_key is None


def _write_user_config(text):
    path = config.user_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def test_old_layout_is_read_and_converted_on_save():
    _write_user_config(
        '[ai]\nmodel = "gpt-6-luna"\napi_key = "file-key"\n'
        "input_price = 1\noutput_price = 2\n"
    )
    ai = config.load_config().ai
    assert (ai.provider, ai.model, ai.api_key) == ("openai", "gpt-6-luna", "file-key")
    assert ai.price_override

    # The old settings are OpenAI's: they don't carry over to Anthropic...
    config.save_ai_settings("anthropic", {}, 1024)
    ai = config.load_config().ai
    assert ai.model == "claude-haiku-5-5"
    assert ai.api_key is None
    assert ai.price_override is None
    # ...but are still there after switching back.
    config.save_ai_settings("openai", {}, 1024)
    ai = config.load_config().ai
    assert (ai.model, ai.api_key) == ("gpt-6-luna", "file-key")
    assert ai.price_override


def test_old_layout_with_base_url_keeps_working():
    config.set_stored_api_key("the-key")
    _write_user_config('[ai]\nmodel = "m"\nbase_url = "http://localhost:1/v1"\n')
    ai = config.load_config().ai
    assert (ai.provider, ai.model, ai.api_key) == ("custom", "m", "the-key")
    assert ai.base_url == "http://localhost:1/v1"


def test_setup_problem():
    config.save_ai_settings("ollama", {}, 1024)
    assert "model" in config.load_config().ai.setup_problem()
    config.save_ai_settings("ollama", {"ollama": {"model": "llava"}}, 1024)
    assert config.load_config().ai.setup_problem() is None  # needs no key
    config.save_ai_settings("anthropic", {}, 1024)
    assert "Anthropic API key" in config.load_config().ai.setup_problem()
