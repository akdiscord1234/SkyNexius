"""Settings tab: view and persist the engine tunables.

The tab edits a saved JSON file of overrides (see ``skynexius/settings_store``)
and never touches the engine directly. Saving does not change a stream that is
already running: the engine copies its settings when it starts, so a saved
change applies to the next run. The tab says so in plain words.

Only tunables whose value is a number or a string are editable. The
``ghost_sigma_nm`` mapping is shown read-only, because a per-leg table does not
fit a single text box.
"""

from __future__ import annotations

from dataclasses import fields

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import (QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                             QPushButton, QScrollArea, QVBoxLayout, QWidget)

from .. import settings_store
from ..engine import config as cfg
from . import theme

#: Fields the tab does not edit, with the reason shown to the user.
READ_ONLY = {'ghost_sigma_nm': 'per-leg table, edit the JSON file directly'}

NOTE = ('Saved changes apply to the next run. A stream that is already '
        'running keeps the settings it started with.')


class SettingsTab(QWidget):
    """Editable view of the saved engine settings."""

    settings_changed = pyqtSignal(object)

    def __init__(self, path: str | None = None, parent=None) -> None:
        super().__init__(parent)
        self.path = path
        self._editors: dict[str, QLineEdit] = {}

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        title = QLabel('ENGINE SETTINGS')
        title.setFont(theme.base_font(11, True))
        title.setStyleSheet(f'color: {theme.MUTED.name()};')
        layout.addWidget(title)

        self.path_label = QLabel('')
        self.path_label.setStyleSheet(f'color: {theme.MUTED.name()};')
        self.path_label.setWordWrap(True)
        layout.addWidget(self.path_label)

        note = QLabel(NOTE)
        note.setWordWrap(True)
        note.setStyleSheet(f'color: {theme.CAUTION.name()};')
        layout.addWidget(note)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        form_host = QWidget()
        self.form = QFormLayout(form_host)
        scroll.setWidget(form_host)
        layout.addWidget(scroll, 1)

        buttons = QHBoxLayout()
        self.save_button = QPushButton('Save')
        self.save_button.clicked.connect(self.save)
        buttons.addWidget(self.save_button)
        self.reset_button = QPushButton('Reset to defaults')
        self.reset_button.clicked.connect(self.reset)
        buttons.addWidget(self.reset_button)
        buttons.addStretch(1)
        layout.addLayout(buttons)

        self.status = QLabel('')
        self.status.setWordWrap(True)
        self.status.setStyleSheet(f'color: {theme.MUTED.name()};')
        layout.addWidget(self.status)

        self.reload()

    # ------------------------------------------------------------------
    def _build_editors(self) -> None:
        for editor in self._editors.values():
            editor.deleteLater()
        while self.form.rowCount():
            self.form.removeRow(0)
        self._editors.clear()
        for item in fields(cfg.EngineSettings):
            if item.name in READ_ONLY:
                value = QLabel(READ_ONLY[item.name])
                value.setStyleSheet(f'color: {theme.MUTED.name()};')
                self.form.addRow(item.name, value)
                continue
            editor = QLineEdit()
            self.form.addRow(item.name, editor)
            self._editors[item.name] = editor

    def reload(self) -> None:
        """Show the saved settings (defaults plus saved overrides)."""
        target = settings_store.path_for(self.path)
        self.path_label.setText(f'Settings file: {target}')
        try:
            settings = settings_store.load_settings(self.path)
        except (ValueError, OSError) as error:
            self.status.setText(f'Could not read the settings file: {error}')
            self.status.setStyleSheet(f'color: {theme.WARNING.name()};')
            settings = cfg.EngineSettings()
        current = settings_store.settings_dict(settings)
        if not self._editors:
            self._build_editors()
        for name, editor in self._editors.items():
            editor.setText(str(current[name]))
        self.status.setText('Loaded saved settings.')
        self.status.setStyleSheet(f'color: {theme.MUTED.name()};')

    def _collect(self) -> dict:
        """Read the editors, coercing each value to its default's type."""
        defaults = settings_store.settings_dict(cfg.EngineSettings())
        overrides: dict = {}
        for name, editor in self._editors.items():
            text = editor.text().strip()
            default = defaults[name]
            if text == '' or text == str(default):
                continue
            try:
                overrides[name] = (int(text) if isinstance(default, int)
                                   else float(text))
            except ValueError as error:
                raise ValueError(f'{name}: {text!r} is not a number') from error
        return overrides

    def save(self, *_args) -> None:
        """Persist the edited values and report where they went."""
        try:
            overrides = self._collect()
            settings = settings_store.apply_overrides(overrides)
            target = settings_store.save_settings(settings, self.path)
        except (ValueError, OSError) as error:
            self.status.setText(f'Not saved: {error}')
            self.status.setStyleSheet(f'color: {theme.WARNING.name()};')
            return
        count = len(overrides)
        self.status.setText(
            f'Saved {count} change{"" if count == 1 else "s"} to {target}. '
            'Applies to the next run.')
        self.status.setStyleSheet(f'color: {theme.OK.name()};')
        self.settings_changed.emit(settings)

    def reset(self, *_args) -> None:
        """Delete the saved file and reload the documented defaults."""
        try:
            settings_store.clear_settings(self.path)
        except OSError as error:
            self.status.setText(f'Not reset: {error}')
            self.status.setStyleSheet(f'color: {theme.WARNING.name()};')
            return
        self.reload()
        self.status.setText('Reset to documented defaults.')
        self.status.setStyleSheet(f'color: {theme.OK.name()};')
        self.settings_changed.emit(cfg.EngineSettings())
