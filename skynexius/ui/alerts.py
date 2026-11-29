"""Alerts: severity, acknowledge, snooze, and the WARNING-only pop-up.

The engine decides *whether* the order is breaking down (with hysteresis). This
module only presents it: a warning raises a pop-up and a sound once per alert
identity, everything else goes to a non-blocking banner, and the operator can
acknowledge or snooze an alert without hiding a new one.

``AlertController`` is pure Qt-core (no widgets), so the behaviour is testable
without showing a window.
"""

from __future__ import annotations

from dataclasses import dataclass

from PyQt6.QtCore import QObject, QTimer, Qt, pyqtSignal
from PyQt6.QtWidgets import (QAbstractItemView, QApplication, QHBoxLayout,
                             QHeaderView, QLabel, QMessageBox, QPushButton,
                             QTableWidget, QTableWidgetItem, QVBoxLayout,
                             QWidget)

from ..engine import config as cfg
from ..engine.types import (SEVERITY_RANK, WARNING, Breakdown, Snapshot)
from . import theme

ACTIVE = 'active'
ACKED = 'acked'
SNOOZED = 'snoozed'


@dataclass
class AlertEntry:
    """One alert as the panel shows it."""

    breakdown_id: str
    kind: str
    severity: str
    aircraft: tuple[str, ...]
    text: str
    explanation: str
    added_s: float
    state: str = ACTIVE


class AlertController(QObject):
    """Tracks alert identity across updates and applies operator actions."""

    changed = pyqtSignal()
    warning_raised = pyqtSignal(object)

    def __init__(self, settings: cfg.EngineSettings | None = None,
                 sound=None, snooze_s: float = 60.0,
                 forget_after: int = 10, parent=None) -> None:
        super().__init__(parent)
        self.settings = settings or cfg.EngineSettings()
        self._sound = sound or (lambda: None)
        self.snooze_s = float(snooze_s)
        self.forget_after = int(forget_after)
        self.entries: dict[str, AlertEntry] = {}
        self.banner = ''
        self.warning_count = 0
        self.current_t_s = 0.0
        self._seen: dict[str, int] = {}
        self._acked: set[str] = set()
        self._snoozed: dict[str, float] = {}
        self._index = 0

    # ------------------------------------------------------------------
    def update(self, snapshot: Snapshot) -> None:
        """Apply one engine update."""
        self._index += 1
        self.current_t_s = snapshot.t_s
        current = {item.breakdown_id: item for item in snapshot.breakdowns}
        for breakdown_id, breakdown in current.items():
            first_seen = breakdown_id not in self.entries
            entry = self.entries.get(breakdown_id)
            if entry is None:
                entry = AlertEntry(
                    breakdown_id=breakdown_id, kind=breakdown.kind,
                    severity=breakdown.severity,
                    aircraft=breakdown.aircraft,
                    text=self._text(breakdown),
                    explanation=breakdown.explanation,
                    added_s=snapshot.t_s)
                self.entries[breakdown_id] = entry
            else:
                entry.severity = breakdown.severity
                entry.explanation = breakdown.explanation
                entry.text = self._text(breakdown)
            self._seen[breakdown_id] = self._index
            if breakdown_id in self._acked:
                entry.state = ACKED
            elif self._snoozed.get(breakdown_id, -1.0) > snapshot.t_s:
                entry.state = SNOOZED
            else:
                entry.state = ACTIVE
            if (first_seen and breakdown.severity == WARNING
                    and entry.state == ACTIVE):
                self.warning_count += 1
                self._sound()
                self.warning_raised.emit(breakdown)

        for breakdown_id in list(self.entries):
            if (self._index - self._seen.get(breakdown_id, -10 ** 9)
                    > self.forget_after):
                self.entries.pop(breakdown_id, None)
                self._acked.discard(breakdown_id)
                self._snoozed.pop(breakdown_id, None)

        # The banner intentionally excludes warnings: those get the pop-up.
        active = [entry for entry in self.entries.values()
                  if entry.state == ACTIVE and entry.severity != WARNING]
        self.banner = ''
        if active:
            best = max(active, key=lambda entry: (
                SEVERITY_RANK[entry.severity], entry.added_s))
            self.banner = f'{best.severity.upper()}: {best.text}'
        self.changed.emit()

    # ------------------------------------------------------------------
    def acknowledge(self, breakdown_id: str) -> None:
        if breakdown_id in self.entries:
            self._acked.add(breakdown_id)
            self.entries[breakdown_id].state = ACKED
            self.changed.emit()

    def snooze(self, breakdown_id: str) -> None:
        if breakdown_id in self.entries:
            self._snoozed[breakdown_id] = self.current_t_s + self.snooze_s
            self.entries[breakdown_id].state = SNOOZED
            self.changed.emit()

    def rows(self) -> list[AlertEntry]:
        return sorted(self.entries.values(),
                      key=lambda entry: (-SEVERITY_RANK[entry.severity],
                                         entry.added_s))

    def reset(self) -> None:
        self.entries.clear()
        self._seen.clear()
        self._acked.clear()
        self._snoozed.clear()
        self.banner = ''
        self.warning_count = 0
        self._index = 0
        self.changed.emit()

    @staticmethod
    def _text(breakdown: Breakdown) -> str:
        who = ', '.join(breakdown.aircraft)
        if breakdown.explanation:
            return f'{who}: {breakdown.explanation}'
        return who


class AlertPanel(QWidget):
    """Alert log, banner, acknowledge/snooze, warning pop-up and sound."""

    HEADERS = ['Time', 'Severity', 'Aircraft', 'Alert', 'State']

    def __init__(self, settings: cfg.EngineSettings | None = None,
                 sound=None, popups_enabled: bool = True,
                 parent=None) -> None:
        super().__init__(parent)
        self.popups_enabled = popups_enabled
        self.sound_enabled = True
        self.popup_count = 0
        self.sound_count = 0

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        title = QLabel('ALERTS')
        title.setFont(theme.base_font(10, True))
        title.setStyleSheet(f'color: {theme.MUTED.name()};')
        layout.addWidget(title)

        self.banner = QLabel('')
        self.banner.setWordWrap(True)
        self.banner.setVisible(False)
        layout.addWidget(self.banner)

        self.table = QTableWidget(0, len(self.HEADERS))
        self.table.setHorizontalHeaderLabels(self.HEADERS)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection)
        self.table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.table, 1)

        buttons = QHBoxLayout()
        self.ack_button = QPushButton('Acknowledge')
        self.ack_button.clicked.connect(self._acknowledge)
        self.snooze_button = QPushButton('Snooze 60 s')
        self.snooze_button.clicked.connect(self._snooze)
        buttons.addWidget(self.ack_button)
        buttons.addWidget(self.snooze_button)
        buttons.addStretch(1)
        layout.addLayout(buttons)

        self.controller = AlertController(settings, sound=self._play_sound)
        self.controller.changed.connect(self._refresh)
        self.controller.warning_raised.connect(self._on_warning)

    # ------------------------------------------------------------------
    def update_snapshot(self, snapshot: Snapshot) -> None:
        self.controller.update(snapshot)

    def _play_sound(self) -> None:
        self.sound_count += 1
        if self.sound_enabled:
            QApplication.beep()

    def _on_warning(self, breakdown: Breakdown) -> None:
        self.popup_count += 1
        if not self.popups_enabled:
            return
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle('SkyNexius - warning')
        box.setText(f'{", ".join(breakdown.aircraft)}: '
                    f'{breakdown.explanation}')
        box.setInformativeText('Advisory only. The pilot in command decides.')
        box.setStandardButtons(QMessageBox.StandardButton.Ok)
        box.setModal(False)
        box.show()
        QTimer.singleShot(8000, box.close)

    def _refresh(self) -> None:
        entries = self.controller.rows()
        self.table.setUpdatesEnabled(False)
        self.table.setRowCount(len(entries))
        for row, entry in enumerate(entries):
            values = [f'{entry.added_s:.0f} s', entry.severity,
                      ', '.join(entry.aircraft), entry.text, entry.state]
            for column, text in enumerate(values):
                item = QTableWidgetItem(text)
                if column == 0:
                    item.setData(Qt.ItemDataRole.UserRole, entry.breakdown_id)
                if column == 1:
                    item.setForeground(theme.SEVERITY_COLOURS.get(
                        entry.severity, theme.TEXT))
                if entry.state != ACTIVE:
                    item.setForeground(theme.MUTED)
                self.table.setItem(row, column, item)
        self.table.setUpdatesEnabled(True)

        banner = self.controller.banner
        self.banner.setText(banner)
        self.banner.setVisible(bool(banner))
        if banner:
            self.banner.setStyleSheet(
                f'background: {theme.ADVISORY_BANNER.name()}; color: white;'
                'padding: 4px; border-radius: 4px;')

    def _selected_id(self) -> str | None:
        row = self.table.currentRow()
        if row < 0:
            return None
        item = self.table.item(row, 0)
        return None if item is None else item.data(Qt.ItemDataRole.UserRole)

    def _acknowledge(self) -> None:
        breakdown_id = self._selected_id()
        if breakdown_id:
            self.controller.acknowledge(breakdown_id)

    def _snooze(self) -> None:
        breakdown_id = self._selected_id()
        if breakdown_id:
            self.controller.snooze(breakdown_id)
