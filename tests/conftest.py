from pathlib import Path

import keyring
import pytest
from keyring.backend import KeyringBackend

from metajot import catalog, config
from metajot.providers import PROVIDERS

# pyproject.toml points pytest's --basetemp (and TEMP) into .tmp/, which is
# gitignored - so a fresh clone (e.g. CI) doesn't have it, and pytest won't
# create the missing parent itself.
(Path(__file__).resolve().parent.parent / ".tmp").mkdir(exist_ok=True)


class MemoryKeyring(KeyringBackend):
    priority = 1

    def __init__(self):
        super().__init__()
        self.passwords = {}

    def get_password(self, service, username):
        return self.passwords.get((service, username))

    def set_password(self, service, username, password):
        self.passwords[(service, username)] = password

    def delete_password(self, service, username):
        if (service, username) not in self.passwords:
            raise keyring.errors.PasswordDeleteError("not found")
        del self.passwords[(service, username)]


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """Keeps tests away from the real credential store, user config folder,
    project config.toml and API key env vars."""
    previous = keyring.get_keyring()
    keyring.set_keyring(MemoryKeyring())
    monkeypatch.setenv("METAJOT_CONFIG_DIR", str(tmp_path / "user"))
    for provider in PROVIDERS.values():
        if provider.key_env:
            monkeypatch.delenv(provider.key_env, raising=False)
    monkeypatch.setattr(catalog, "_loaded", None)
    monkeypatch.chdir(tmp_path)
    config.reload_settings()
    yield tmp_path
    keyring.set_keyring(previous)
