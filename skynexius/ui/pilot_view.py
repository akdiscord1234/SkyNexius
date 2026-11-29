"""Pilot View: the picture as one aircraft's pilot would see it.

The operator picks the aircraft of interest from the fused tracks and the page
shows that aircraft's leg, predicted arrival, rank and its position in the
predicted landing order. Everything shown comes from the last
:class:`~skynexius.engine.types.Snapshot`; nothing is computed here.

The page is read-only and carries a permanent ``SIMULATION ONLY - TRANSMIT
DISABLED`` banner, because a pilot-facing page must never look like a clearance
channel.
"""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (QAbstractItemView, QComboBox, QGridLayout,
                             QHeaderView, QLabel, QTableWidget,
                             QTableWidgetItem, QVBoxLayout, QWidget)

from ..engine.airport import PatternGeometry, default_geometry
from ..engine.types import Snapshot
from . import theme

BANNER = 'SIMULATION ONLY - TRANSMIT DISABLED'

#: Empty-state text used until a real snapshot arrives.
EMPTY = 'No traffic yet - waiting for the first engine update'

#: Statistic captions, in display order.
STATS = (('leg', 'Leg'),
         ('leg_confidence', 'Leg confidence'),
         ('eta_s', 'ETA to threshold [s]'),
         ('eta_sigma_s', 'ETA +/- [s]'),
         ('rank', 'Predicted rank'),
         ('ahead', 'Aircraft ahead'),
         ('distance_nm', 'Distance to threshold [nm]'),
         ('agl_ft', 'Height above field [ft]'),
         ('gs_kt', 'Ground speed [kt]'),
         ('alt_ft', 'Altitude MSL [ft]'))


class PilotView(QWidget):
    """Own-aircraft view built from a :class:`Snapshot`."""

    HEADERS = ['#', 'Callsign', 'Leg', 'ETA [s]', '+/- [s]', 'Relative']

    def __init__(self, geometry: PatternGeometry | None = None,
                 parent=None) -> None:
        super().__init__(parent)
        self.geometry = geometry or default_geometry()
        self.last_snapshot: Snapshot | None = None
        self._own_callsign: str | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        banner = QLabel(BANNER)
        banner.setAlignment(Qt.AlignmentFlag.AlignCenter)
        banner.setFont(theme.base_font(11, True))
        banner.setStyleSheet(
            f'color: {theme.BACKGROUND.name()};'
            f'background: {theme.ADVISORY_BANNER.name()};padding: 6px;')
        layout.addWidget(banner)

        header = QGridLayout()
        header.addWidget(QLabel('Own aircraft'), 0, 0)
        self.selector = QComboBox()
        self.selector.setMinimumWidth(160)
        self.selector.currentTextChanged.connect(self._on_own_changed)
        header.addWidget(self.selector, 0, 1)
        self.status = QLabel(EMPTY)
        self.status.setStyleSheet(f'color: {theme.MUTED.name()};')
        header.addWidget(self.status, 0, 2)
        header.setColumnStretch(2, 1)
        layout.addLayout(header)

        self.stale_label = QLabel('')
        self.stale_label.setStyleSheet(f'color: {theme.WARNING.name()};')
        self.stale_label.setVisible(False)
        layout.addWidget(self.stale_label)

        stats = QGridLayout()
        self.fields: dict[str, QLabel] = {}
        for index, (key, caption) in enumerate(STATS):
            row, column = divmod(index, 2)
            caption_label = QLabel(caption)
            caption_label.setStyleSheet(f'color: {theme.MUTED.name()};')
            value = QLabel('-')
            value.setFont(theme.base_font(11, True))
            stats.addWidget(caption_label, row * 2, column)
            stats.addWidget(value, row * 2 + 1, column)
            self.fields[key] = value
        layout.addLayout(stats)

        title = QLabel('PREDICTED LANDING ORDER')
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
    def _on_own_changed(self, callsign: str) -> None:
        self._own_callsign = callsign or None
        if self.last_snapshot is not None:
            self._render(self.last_snapshot)

    def _refresh_selector(self, snapshot: Snapshot) -> None:
        """Offer every airborne callsign, keeping the operator's choice."""
        callsigns = [track.callsign for track in snapshot.tracks
                     if not track.is_ghost]
        wanted = self._own_callsign
        self.selector.blockSignals(True)
        self.selector.clear()
        self.selector.addItems(callsigns)
        if wanted in callsigns:
            self.selector.setCurrentText(wanted)
        elif callsigns:
            self.selector.setCurrentIndex(0)
            wanted = callsigns[0]
        else:
            wanted = None
        self.selector.blockSignals(False)
        self._own_callsign = wanted

    def apply_snapshot(self, snapshot: Snapshot) -> None:
        """Render one engine update."""
        self.last_snapshot = snapshot
        self._refresh_selector(snapshot)
        self._render(snapshot)

    def _render(self, snapshot: Snapshot) -> None:
        own = next((track for track in snapshot.tracks
                    if track.callsign == self._own_callsign), None)
        if own is None:
            for label in self.fields.values():
                label.setText('-')
            self.table.setRowCount(0)
            self.status.setText(EMPTY if not snapshot.tracks
                                else 'Pick an aircraft above')
            return

        rank = next((entry.rank for entry in snapshot.order
                     if entry.callsign == own.callsign), None)
        distance_nm = self.geometry.distance_to_threshold_nm(
            own.lat_deg, own.lon_deg)
        agl_ft = self.geometry.altitude_agl_ft(own.alt_ft)
        values = {
            'leg': own.leg,
            'leg_confidence': f'{own.leg_confidence:.2f}',
            'eta_s': '-' if own.eta_s is None else f'{own.eta_s:.0f}',
            'eta_sigma_s': ('-' if own.eta_sigma_s is None
                            else f'{own.eta_sigma_s:.0f}'),
            'rank': '-' if rank is None else str(rank),
            'ahead': '-' if rank is None else str(max(0, rank - 1)),
            'distance_nm': f'{distance_nm:.2f}',
            'agl_ft': f'{agl_ft:.0f}',
            'gs_kt': f'{own.gs_kt:.0f}',
            'alt_ft': f'{own.alt_ft:.0f}',
        }
        for key, text in values.items():
            self.fields[key].setText(text)

        self.status.setText(
            f'{own.callsign} - {own.leg}'
            + ('' if rank is None else f' - predicted number {rank}'))
        self._render_order(snapshot, own.callsign)

    def _render_order(self, snapshot: Snapshot, own_callsign: str) -> None:
        """Show the whole order, marking where the own aircraft sits."""
        entries = snapshot.order
        own_rank = next((entry.rank for entry in entries
                         if entry.callsign == own_callsign), None)
        legs = {track.callsign: track.leg for track in snapshot.tracks}
        self.table.setUpdatesEnabled(False)
        self.table.setRowCount(len(entries))
        for row, entry in enumerate(entries):
            if entry.callsign == own_callsign:
                relative = 'you'
            elif own_rank is None:
                relative = '-'
            elif entry.rank < own_rank:
                relative = 'ahead'
            else:
                relative = 'behind'
            values = [str(entry.rank), entry.callsign,
                      legs.get(entry.callsign, '-'),
                      f'{entry.eta_s:.0f}', f'{entry.eta_sigma_s:.0f}',
                      relative]
            for column, text in enumerate(values):
                item = QTableWidgetItem(text)
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if entry.callsign == own_callsign:
                    item.setForeground(theme.OK)
                elif relative == 'ahead':
                    item.setForeground(theme.CAUTION)
                self.table.setItem(row, column, item)
        self.table.setUpdatesEnabled(True)

    def set_stale(self, stale: bool, age_s: float | None) -> None:
        """Flag the picture as not current."""
        if stale:
            shown = 0.0 if age_s is None else age_s
            self.stale_label.setText(f'STALE - no data for {shown:.0f} s')
            self.stale_label.setVisible(True)
        else:
            self.stale_label.setVisible(False)
