import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from PySide6.QtWidgets import QApplication

from metajot import catalog, config
from metajot.gui.settings_dialog import SettingsDialog, check_connection
from metajot.providers import PROVIDERS


@pytest.fixture
def dialog(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    config.set_stored_api_key("openai-key", "openai")
    config.save_ai_settings("openai", {"openai": {"model": "gpt-6-sol"}}, 1024)
    config.reload_settings()
    yield SettingsDialog()
    app.processEvents()


def _switch(dialog, provider):
    dialog.provider_combo.setCurrentIndex(dialog.provider_combo.findData(provider))


def _shown(dialog):
    return (
        dialog.api_key_edit.text(),
        dialog.model_combo.currentText(),
        dialog.base_url_edit.text(),
    )


def test_switching_providers_keeps_each_ones_values(dialog):
    openai = ("openai-key", "gpt-6-sol", "https://api.openai.com/v1")
    assert _shown(dialog) == openai

    _switch(dialog, "anthropic")
    assert _shown(dialog) == ("", "claude-haiku-5-5", "https://api.anthropic.com/v1")
    dialog.api_key_edit.setText("anthropic-key")
    dialog.model_combo.setEditText("claude-sonnet-5-6")

    _switch(dialog, "openai")
    assert _shown(dialog) == openai
    _switch(dialog, "anthropic")
    dialog.save()

    ai = config.settings.ai
    assert (ai.provider, ai.model, ai.api_key) == (
        "anthropic",
        "claude-sonnet-5-6",
        "anthropic-key",
    )
    reopened = SettingsDialog()
    _switch(reopened, "openai")
    assert _shown(reopened) == openai


def test_cancel_saves_nothing(dialog):
    _switch(dialog, "anthropic")
    dialog.api_key_edit.setText("anthropic-key")
    _switch(dialog, "openai")
    dialog.reject()
    assert config.get_stored_api_key("anthropic") is None
    assert config.load_config().ai.provider == "openai"


def test_update_keeps_a_model_that_left_the_list(dialog, monkeypatch):
    dialog.api_key_edit.setText("unsaved-key")
    new = catalog.Catalog(
        {"updated": "2999", "providers": {"openai": {"new": {"price": [1, 1, 2]}}}}
    )
    monkeypatch.setattr(catalog, "_loaded", new)
    dialog._on_update_finished([])
    assert _shown(dialog)[:2] == ("unsaved-key", "gpt-6-sol")
    assert dialog.model_combo.count() == 1
    assert "stays selected" in dialog.model_note.text()

    dialog.save()
    assert config.settings.ai.model == "gpt-6-sol"


def test_old_key_for_a_custom_url_survives_saving():
    QApplication.instance() or QApplication([])
    config.set_stored_api_key("the-key")
    path = config.user_config_path()
    path.parent.mkdir(parents=True)
    path.write_text('[ai]\nmodel = "m"\nbase_url = "http://localhost:1/v1"\n')
    config.reload_settings()
    SettingsDialog().save()
    ai = config.settings.ai
    assert (ai.provider, ai.model, ai.api_key) == ("custom", "m", "the-key")


def test_connection_check_sends_what_anthropic_requires():
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append((self.path, dict(self.headers)))
            body = b'{"id": "claude-haiku-5-5", "type": "model"}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_port}/v1"
        check_connection(PROVIDERS["anthropic"], url, "the-key", "claude-haiku-5-5")
    finally:
        server.shutdown()
        server.server_close()
    [(path, headers)] = requests
    assert path == "/v1/models/claude-haiku-5-5"
    assert headers["Authorization"] == "Bearer the-key"
    assert headers["anthropic-version"]
