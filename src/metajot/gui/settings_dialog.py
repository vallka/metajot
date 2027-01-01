import threading
from dataclasses import dataclass

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QGuiApplication, QStandardItem, QStandardItemModel
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QCompleter,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableView,
    QVBoxLayout,
)

from metajot import catalog, config
from metajot.config import settings
from metajot.providers import PROVIDERS, Provider

# The key test is a single quick request - don't let it hang or retry.
TEST_TIMEOUT_SECONDS = 20


@dataclass
class ProviderDraft:
    """A provider's values as entered in the dialog, not saved yet."""

    api_key: str
    model: str
    base_url: str


class NoWheelComboBox(QComboBox):
    """Doesn't change its value when the mouse wheel passes over it."""

    def wheelEvent(self, event) -> None:
        event.ignore()


def check_connection(
    provider: Provider, base_url: str, api_key: str, model: str
) -> None:
    """Checks the key and that the model is available, without generating
    anything. Raises if something's wrong."""
    from openai import NotFoundError, OpenAI

    client = OpenAI(
        api_key=api_key or "none",
        base_url=base_url,
        timeout=TEST_TIMEOUT_SECONDS,
        max_retries=0,
        default_headers=provider.models_headers,
    )
    if provider.id == "openrouter":
        # Its model list is public, so it says nothing about the key.
        client.get("/key", cast_to=object)
    else:
        try:
            client.models.retrieve(model)
            return
        except NotFoundError:
            pass  # or the server can only list its models
    ids = {m.id.removeprefix("models/") for m in client.models.list()}
    if model not in ids:
        raise ValueError(f"Connected, but model {model} is not available.")


def _price_text(value: float) -> str:
    return f"${value:g}" if value < 0.1 else f"${value:.2f}"


class SettingsDialog(QDialog):
    """Edits the AI provider and, for each provider separately, its API key
    (saved to the OS credential store), model and base URL (saved with the
    other [ai] settings to the user config.toml)."""

    # Error messages of a finished model list update.
    _update_finished = Signal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.setMinimumWidth(620)
        # Filled as providers are shown, so switching back and forth keeps
        # what was entered; only these are saved.
        self._drafts: dict[str, ProviderDraft] = {}

        layout = QVBoxLayout(self)
        form = QFormLayout()

        self.provider_combo = NoWheelComboBox()
        for provider in PROVIDERS.values():
            self.provider_combo.addItem(provider.name, provider.id)
        form.addRow("Provider:", self.provider_combo)

        self.base_url_edit = QLineEdit()
        self.base_url_edit.setToolTip(
            "The provider's OpenAI-compatible API address. Change it only to "
            "use a proxy; clear it to go back to the standard one."
        )
        form.addRow("Base URL:", self.base_url_edit)

        self.api_key_edit = QLineEdit()
        self.api_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        show_key = QCheckBox("Show")
        show_key.toggled.connect(
            lambda on: self.api_key_edit.setEchoMode(
                QLineEdit.EchoMode.Normal if on else QLineEdit.EchoMode.Password
            )
        )
        test_btn = QPushButton("Test")
        test_btn.setAutoDefault(False)
        test_btn.setToolTip("Check the key and that the model is available.")
        test_btn.clicked.connect(self.test_key)
        key_row = QHBoxLayout()
        key_row.addWidget(self.api_key_edit, 1)
        key_row.addWidget(show_key)
        key_row.addWidget(test_btn)
        form.addRow("API key:", key_row)

        self.key_note = QLabel()
        self.key_note.setWordWrap(True)
        self.key_note.setOpenExternalLinks(True)
        self.key_note.setStyleSheet("color: gray;")
        form.addRow("", self.key_note)

        self.model_combo = self._create_model_combo()
        self.update_btn = QPushButton("Update models and prices")
        self.update_btn.setAutoDefault(False)
        self.update_btn.setToolTip(
            "Download the current models and prices from models.dev. Your "
            "settings, including the selected model, don't change."
        )
        self.update_btn.clicked.connect(self.update_models)
        model_row = QHBoxLayout()
        model_row.addWidget(self.model_combo, 1)
        model_row.addWidget(self.update_btn)
        form.addRow("Model:", model_row)

        self.model_note = QLabel()
        self.model_note.setWordWrap(True)
        self.model_note.setStyleSheet("color: gray;")
        form.addRow("", self.model_note)

        self.max_dim_spin = QSpinBox()
        self.max_dim_spin.setRange(256, 4096)
        self.max_dim_spin.setSingleStep(128)
        self.max_dim_spin.setSuffix(" px")
        self.max_dim_spin.setValue(settings.ai.max_image_dimension)
        self.max_dim_spin.setToolTip(
            "Photos are downscaled to this size on the long edge before being "
            "sent to the AI - larger is more detailed but slower and costlier."
        )
        form.addRow("Max image size:", self.max_dim_spin)

        layout.addLayout(form)

        self.status_label = QLabel()
        self.status_label.setWordWrap(True)
        self.status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.status_label.setVisible(False)
        layout.addWidget(self.status_label)

        location = QLabel(
            f"Settings file: {config.user_config_path()}\n"
            "API keys are stored in the system credential store, not in a file."
        )
        location.setStyleSheet("color: gray;")
        location.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(location)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save
            | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self._provider_id = settings.ai.provider
        self.provider_combo.setCurrentIndex(
            self.provider_combo.findData(self._provider_id)
        )
        self._show_provider()
        self.provider_combo.currentIndexChanged.connect(self._provider_changed)
        self.base_url_edit.editingFinished.connect(self._base_url_edited)
        self.model_combo.editTextChanged.connect(self._update_model_note)
        self._update_finished.connect(self._on_update_finished)

    def _create_model_combo(self) -> QComboBox:
        """An editable combo box whose list shows the models' prices."""
        combo = NoWheelComboBox()
        combo.setEditable(True)
        combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        combo.setToolTip("Pick a model, or type the name of any vision-capable one.")

        self._models = QStandardItemModel(0, 3, self)
        combo.setModel(self._models)
        combo.setModelColumn(0)

        view = QTableView()
        view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        view.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        view.setShowGrid(False)
        view.verticalHeader().hide()
        view.verticalHeader().setDefaultSectionSize(22)
        combo.setView(view)
        self._models.setHorizontalHeaderLabels(["Model", "Input $/1M", "Output $/1M"])
        header = view.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)

        # Typing part of a name (e.g. "haiku") finds it in a long list.
        completer = QCompleter(self._models, combo)
        completer.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        completer.setFilterMode(Qt.MatchFlag.MatchContains)
        completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        combo.setCompleter(completer)
        return combo

    @property
    def provider(self) -> Provider:
        return PROVIDERS[self._provider_id]

    def _base_url(self) -> str:
        return self.base_url_edit.text().strip() or self.provider.base_url

    def _model(self) -> str:
        return self.model_combo.currentText().strip()

    def _file_settings(self) -> dict:
        return settings.ai.providers.get(self._provider_id, {})

    def _effective_key(self) -> str:
        """The key that would be used if the dialog were saved now."""
        key, source = config.resolve_api_key(
            self._provider_id, self._file_settings().get("api_key")
        )
        if source == "env":
            return key
        typed = self.api_key_edit.text().strip()
        return typed or (key if source == "config" else "") or ""

    def _load_draft(self) -> ProviderDraft:
        """The saved values of the current provider."""
        # Pre-filled only with the key stored by this dialog - one coming
        # from an env var or the config.toml file is managed there instead.
        api_key = config.get_stored_api_key(self._provider_id) or ""
        current = self._provider_id == settings.ai.provider
        if not api_key and current and settings.ai.api_key_source == "keyring":
            # The key from before there were providers (see load_config()).
            api_key = settings.ai.api_key
        saved = self._file_settings()
        return ProviderDraft(
            api_key=api_key,
            model=saved.get("model") or self.provider.default_model,
            base_url=saved.get("base_url") or self.provider.base_url,
        )

    def _store_draft(self) -> None:
        self._drafts[self._provider_id] = ProviderDraft(
            api_key=self.api_key_edit.text().strip(),
            model=self._model(),
            base_url=self._base_url(),
        )

    def _provider_changed(self) -> None:
        self._store_draft()
        self._provider_id = self.provider_combo.currentData()
        if self.update_btn.isEnabled():
            # A finished update's message may be about the other provider.
            self.status_label.setVisible(False)
        self._show_provider()

    def _show_provider(self) -> None:
        draft = self._drafts.get(self._provider_id) or self._load_draft()
        self.api_key_edit.setText(draft.api_key)
        self.api_key_edit.setPlaceholderText(
            "" if self.provider.key_required else "Optional"
        )
        self.base_url_edit.setText(draft.base_url)
        self.base_url_edit.setPlaceholderText(
            self.provider.base_url or "e.g. http://localhost:1234/v1"
        )
        self.key_note.setText(self._key_note())
        self.key_note.setVisible(bool(self.key_note.text()))
        self._fill_models(draft.model)

    def _base_url_edited(self) -> None:
        if not self.base_url_edit.text().strip():
            self.base_url_edit.setText(self.provider.base_url)
        if not self.provider.catalog_id:
            self._fill_models(self._model())

    def _key_note(self) -> str:
        _, source = config.resolve_api_key(
            self._provider_id, self._file_settings().get("api_key")
        )
        if source == "env":
            return (
                f"Note: the {self.provider.key_env} environment variable is set "
                "and takes priority over the key entered here."
            )
        if source == "config":
            return (
                "Currently using the api_key from the config.toml file. A key "
                "entered here takes priority over it."
            )
        if url := self.provider.key_url:
            return f'Get a key at <a href="{url}">{url}</a>'
        return ""

    def _fill_models(self, selected: str) -> None:
        """Lists the provider's models. The selected one stays selected even
        if it isn't (or is no longer) among them."""
        self._models.removeRows(0, self._models.rowCount())
        index = -1
        models = catalog.get_catalog().models(self._provider_id, self._base_url())
        for row, model in enumerate(models):
            cells = [model.id, "", ""]
            if model.price:
                cells[1:] = [
                    _price_text(model.price.input),
                    _price_text(model.price.output),
                ]
            items = [QStandardItem(text) for text in cells]
            for item in items[1:]:
                item.setTextAlignment(
                    Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
                )
            self._models.appendRow(items)
            if model.id == selected:
                index = row
        self.model_combo.setCurrentIndex(index)
        self.model_combo.setEditText(selected)
        self._update_model_note()

    def _update_model_note(self) -> None:
        current = catalog.get_catalog()
        model = self._model()
        offered = {m.id for m in current.models(self._provider_id, self._base_url())}
        price = current.price(self._provider_id, model)
        lines = []
        if self._file_settings().get("input_price") is not None:
            lines.append("Costs are estimated from the prices set in config.toml.")
        elif price:
            lines.append(
                f"{_price_text(price.input)} input / {_price_text(price.output)} "
                f"output per 1M tokens (as of {current.updated})"
            )
        elif model and self.provider.catalog_id:
            lines.append("The price of this model is unknown.")
        if model and offered and model not in offered:
            lines.append(
                "This model isn't in the current list - it may be retired or "
                "unsuitable. It stays selected until you pick another."
            )
        if not offered and not self.provider.catalog_id:
            lines.append(
                "Type a model name, or click Update to ask the server for its "
                "models. It must support images and structured output."
            )
        self.model_note.setText("\n".join(lines))

    def update_models(self) -> None:
        self.update_btn.setEnabled(False)
        self._show_status("Updating models and prices...")
        args = (self._provider_id, self._base_url(), self._effective_key())

        def run() -> None:
            try:
                errors = catalog.update_catalog(*args)
            except Exception as e:
                errors = [f"Update failed: {e}"]
            try:
                self._update_finished.emit(errors)
            except RuntimeError:
                pass  # the dialog is gone

        # A daemon thread: closing the dialog or the app needn't wait for it.
        threading.Thread(target=run, daemon=True).start()

    def _on_update_finished(self, errors: list[str]) -> None:
        self.update_btn.setEnabled(True)
        self._fill_models(self._model())
        self._show_status("\n".join(errors) or "Models and prices updated.")

    def _show_status(self, text: str) -> None:
        self.status_label.setText(text)
        self.status_label.setVisible(True)

    def _missing_input(self) -> str:
        if not self._base_url():
            return "Enter the base URL first."
        if not self._model():
            return "Select or enter a model first."
        return ""

    def test_key(self) -> None:
        api_key = self._effective_key()
        problem = self._missing_input()
        if not problem and self.provider.key_required and not api_key:
            problem = "Enter an API key first."
        if problem:
            QMessageBox.warning(self, "Cannot test", problem)
            return
        QGuiApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        error = None
        try:
            check_connection(self.provider, self._base_url(), api_key, self._model())
        except Exception as e:
            error = f"{type(e).__name__}: {e}"
        finally:
            QGuiApplication.restoreOverrideCursor()
        if error:
            QMessageBox.warning(self, "Test failed", error)
            return
        QMessageBox.information(
            self, "Test passed", f"Connected: model {self._model()} is available."
        )

    def save(self) -> None:
        if problem := self._missing_input():
            QMessageBox.warning(self, "Cannot save", problem)
            return
        self._store_draft()
        try:
            for provider_id, draft in self._drafts.items():
                if draft.api_key != (config.get_stored_api_key(provider_id) or ""):
                    config.set_stored_api_key(draft.api_key or None, provider_id)
        except Exception as e:
            env = self.provider.key_env
            QMessageBox.warning(
                self,
                "Could not save API key",
                f"The system credential store is unavailable: {e}"
                + (
                    f"\n\nYou can set the {env} environment variable instead."
                    if env
                    else ""
                ),
            )
            return
        config.save_ai_settings(
            provider=self._provider_id,
            providers={
                provider_id: {"model": draft.model, "base_url": draft.base_url}
                for provider_id, draft in self._drafts.items()
            },
            max_image_dimension=self.max_dim_spin.value(),
        )
        config.reload_settings()
        self.accept()
