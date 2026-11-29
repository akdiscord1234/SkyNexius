"""Predicted landing order strip with per-aircraft confidence."""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (QAbstractItemView, QHeaderView, QLabel,
                             QTableWidget, QTableWidgetItem, QVBoxLayout,
                             QWidget)

from ..engine.types import Snapshot
from . import theme


class OrderStrip(QWidget):
    """The landing order the pilots are forming, with confidence."""

    HEADERS = ['#', 'Callsign', 'ETA [s]', '+/- [s]', 'Confidence', 'Gap [s]']

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        title = QLabel('PREDICTED LANDING ORDER')
        title.setFont(theme.base_font(10, True))
        title.setStyleSheet(f'color: {theme.MUTED.name()};')
        layout.addWidget(title)

        self.status = QLabel('No landing order yet - waiting for traffic')
        self.status.setStyleSheet(f'color: {theme.MUTED.name()};')
        layout.addWidget(self.status)

        self.stale = False
        self.stale_label = QLabel('')
        self.stale_label.setStyleSheet(f'color: {theme.WARNING.name()};')
        self.stale_label.setVisible(False)
        layout.addWidget(self.stale_label)

        self.table = QTableWidget(0, len(self.HEADERS))
        self.table.setHorizontalHeaderLabels(self.HEADERS)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(
            QAbstractItemView.SelectionMode.NoSelection)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.table, 1)

    # ------------------------------------------------------------------
    def set_snapshot(self, snapshot: Snapshot) -> None:
        entries = snapshot.order
        self.table.setUpdatesEnabled(False)
        self.table.setRowCount(len(entries))
        previous_eta = None
        for row, entry in enumerate(entries):
            gap = '' if previous_eta is None else f'{entry.eta_s - previous_eta:.0f}'
            previous_eta = entry.eta_s
            values = [str(entry.rank), entry.callsign, f'{entry.eta_s:.0f}',
                      f'{entry.eta_sigma_s:.0f}', f'{entry.confidence:.2f}',
                      gap]
            for column, text in enumerate(values):
                item = QTableWidgetItem(text)
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if column == 4:
                    item.setForeground(self._confidence_colour(
                        entry.confidence))
                if column == 1 and entry.rank == 1:
                    item.setForeground(theme.OK)
                self.table.setItem(row, column, item)
        self.table.setUpdatesEnabled(True)
        if entries:
            top = entries[0]
            self.status.setText(
                f'{len(entries)} aircraft - next {top.callsign} in '
                f'{max(0.0, top.eta_s - snapshot.t_s):.0f} s')
        else:
            self.status.setText('No landing order yet - waiting for traffic')

    @staticmethod
    def _confidence_colour(confidence: float) -> QColor:
        if confidence >= 0.8:
            return theme.OK
        if confidence >= 0.6:
            return theme.CAUTION
        return theme.WARNING

    def set_stale(self, stale: bool, age_s: float | None) -> None:
        """Flag the order as not current (no fresh engine update)."""
        self.stale = bool(stale)
        if self.stale:
            shown = 0.0 if age_s is None else age_s
            self.stale_label.setText(f'STALE - no data for {shown:.0f} s')
            self.stale_label.setVisible(True)
        else:
            self.stale_label.setVisible(False)
