"""Automated Advisory page: the informational lines the engine emits.

Every advisory comes from the fixed templates in ``engine/advisories.py``; this
page only displays them. It never composes text, never transmits and never
instructs. The permanent banner and the reply-age badge make that visible.

The "reply" is the newest advisory for the field. Its age is measured against
the snapshot clock, and the page flags a reply older than
:data:`REPLY_MAX_AGE_S` so a stale advisory cannot be mistaken for a live one.
"""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (QAbstractItemView, QGridLayout, QHeaderView,
                             QLabel, QTableWidget, QTableWidgetItem,
                             QVBoxLayout, QWidget)

from ..engine.types import Snapshot
from . import theme

BANNER = 'SIMULATION ONLY - TRANSMIT DISABLED'

#: An advisory older than this is shown as stale [s].
REPLY_MAX_AGE_S = 60.0

EMPTY = 'No advisory yet - waiting for the first engine update'


class AdvisoryPage(QWidget):
    """Read-only list of informational advisories plus the latest reply."""

    HEADERS = ['Time [s]', 'Severity', 'Aircraft', 'Advisory']

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.last_snapshot: Snapshot | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        banner = QLabel(BANNER)
        banner.setAlignment(Qt.AlignmentFlag.AlignCenter)
        banner.setFont(theme.base_font(11, True))
        banner.setStyleSheet(
            f'color: {theme.BACKGROUND.name()};'
            f'background: {theme.ADVISORY_BANNER.name()};padding: 6px;')
        layout.addWidget(banner)

        reply_box = QGridLayout()
        caption = QLabel('LATEST INFORMATIONAL REPLY')
        caption.setFont(theme.base_font(10, True))
        caption.setStyleSheet(f'color: {theme.MUTED.name()};')
        reply_box.addWidget(caption, 0, 0)
        self.reply = QLabel(EMPTY)
        self.reply.setWordWrap(True)
        self.reply.setFont(theme.base_font(11))
        reply_box.addWidget(self.reply, 1, 0)
        self.reply_age = QLabel('')
        self.reply_age.setStyleSheet(f'color: {theme.MUTED.name()};')
        reply_box.addWidget(self.reply_age, 2, 0)
        note = QLabel('Information only - never an instruction, never a '
                      'clearance. The pilot in command decides.')
        note.setWordWrap(True)
        note.setStyleSheet(f'color: {theme.MUTED.name()};')
        reply_box.addWidget(note, 3, 0)
        layout.addLayout(reply_box)

        self.stale_label = QLabel('')
        self.stale_label.setStyleSheet(f'color: {theme.WARNING.name()};')
        self.stale_label.setVisible(False)
        layout.addWidget(self.stale_label)

        title = QLabel('ADVISORIES THIS UPDATE')
        title.setFont(theme.base_font(10, True))
        title.setStyleSheet(f'color: {theme.MUTED.name()};')
        layout.addWidget(title)

        self.table = QTableWidget(0, len(self.HEADERS))
        self.table.setHorizontalHeaderLabels(self.HEADERS)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(
            QAbstractItemView.SelectionMode.NoSelection)
        self.table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.table, 1)

    # ------------------------------------------------------------------
    def apply_snapshot(self, snapshot: Snapshot) -> None:
        """Render one engine update."""
        self.last_snapshot = snapshot
        advisories = snapshot.advisories
        self.table.setUpdatesEnabled(False)
        self.table.setRowCount(len(advisories))
        for row, advisory in enumerate(advisories):
            values = [f'{advisory.t_s:.0f}', advisory.severity,
                      advisory.aircraft, advisory.text]
            for column, text in enumerate(values):
                item = QTableWidgetItem(text)
                if column == 1:
                    item.setForeground(theme.SEVERITY_COLOURS.get(
                        advisory.severity, theme.INFO))
                self.table.setItem(row, column, item)
        self.table.setUpdatesEnabled(True)

        if not advisories:
            self.reply.setText(EMPTY)
            self.reply_age.setText('')
            return
        newest = advisories[-1]
        age_s = max(0.0, snapshot.t_s - newest.t_s)
        self.reply.setText(newest.text)
        if age_s > REPLY_MAX_AGE_S:
            self.reply_age.setText(
                f'{newest.aircraft} - reply {age_s:.0f} s old: STALE')
            self.reply_age.setStyleSheet(f'color: {theme.WARNING.name()};')
        else:
            self.reply_age.setText(
                f'{newest.aircraft} - reply {age_s:.0f} s old '
                f'(within {REPLY_MAX_AGE_S:.0f} s)')
            self.reply_age.setStyleSheet(f'color: {theme.OK.name()};')

    def set_stale(self, stale: bool, age_s: float | None) -> None:
        """Flag the whole page as not current."""
        if stale:
            shown = 0.0 if age_s is None else age_s
            self.stale_label.setText(f'STALE - no data for {shown:.0f} s')
            self.stale_label.setVisible(True)
        else:
            self.stale_label.setVisible(False)
