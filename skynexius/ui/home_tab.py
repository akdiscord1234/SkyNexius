"""Home tab: the operator picture for Airport Staff mode.

Layout: mode selector and stream controls, the custom map, the predicted
landing order, the alert panel, the "said vs. happening" table and the
operations counter. The mode selector switches between the Airport Staff page,
the Pilot View and the Automated Advisory page; all three render the same
snapshot and none of them shows invented data.
"""

from __future__ import annotations

import time

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import (QAbstractItemView, QComboBox, QGridLayout,
                             QHBoxLayout, QHeaderView, QLabel, QPushButton,
                             QStackedWidget, QTableWidget, QTableWidgetItem,
                             QVBoxLayout, QWidget)

from ..engine import config as cfg
from ..engine.airport import PatternGeometry, default_geometry
from ..engine.types import Snapshot
from ..workers import StreamWorker
from . import theme
from .advisory_page import AdvisoryPage
from .alerts import AlertPanel
from .map_widget import SkyMap
from .order_strip import OrderStrip
from .pilot_view import PilotView

#: Operating modes of the Home tab.
MODE_STAFF = 0
MODE_PILOT = 1
MODE_ADVISORY = 2
MODE_LABELS = ('Airport Staff', 'Pilot View',
               'Automated Advisory (simulation only)')

#: Counter keys shown in the operations panel.
COUNTER_KEYS = (('updates', 'Updates'), ('landings', 'Landings inferred'),
                ('ghosts', 'Radio ghosts'), ('merges', 'Ghosts promoted'),
                ('identity_conflicts', 'Identity conflicts'),
                ('order_flips', 'Order flips'),
                ('breakdowns', 'Alert updates'))


class HomeTab(QWidget):
    """Airport Staff view: map, order, alerts, mismatch and counters."""

    def __init__(self, geometry: PatternGeometry | None = None,
                 settings: cfg.EngineSettings | None = None,
                 popups_enabled: bool = True, stale_after_s: float = 3.0,
                 parent=None) -> None:
        super().__init__(parent)
        self.settings = settings or cfg.EngineSettings()
        self.geometry = geometry or default_geometry(self.settings)
        self.worker: StreamWorker | None = None
        self.last_snapshot: Snapshot | None = None
        #: Data older than this is flagged as stale (wall-clock seconds).
        self.stale_after_s = float(stale_after_s)
        self._last_snapshot_monotonic: float | None = None

        layout = QVBoxLayout(self)
        layout.addLayout(self._build_header())

        self.pages = QStackedWidget()
        self.pages.addWidget(self._build_staff_page(popups_enabled))
        self.pilot_view = PilotView(self.geometry)
        self.pages.addWidget(self.pilot_view)
        self.advisory_page = AdvisoryPage()
        self.pages.addWidget(self.advisory_page)
        layout.addWidget(self.pages, 1)

        self._age_timer = QTimer(self)
        self._age_timer.setInterval(500)
        self._age_timer.timeout.connect(self._update_age)
        self._age_timer.start()

    # ------------------------------------------------------------------
    def _build_header(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.addWidget(QLabel('Mode'))
        self.mode_combo = QComboBox()
        self.mode_combo.addItems(list(MODE_LABELS))
        self.mode_combo.currentIndexChanged.connect(self._on_mode_changed)
        row.addWidget(self.mode_combo)

        self.start_button = QPushButton('Start simulation')
        self.start_button.clicked.connect(lambda: self.start_simulation())
        self.stop_button = QPushButton('Stop')
        self.stop_button.setEnabled(False)
        self.stop_button.clicked.connect(lambda: self.stop_simulation())
        row.addWidget(self.start_button)
        row.addWidget(self.stop_button)

        self.status_label = QLabel('idle - receive only, advisory only')
        self.status_label.setStyleSheet(f'color: {theme.MUTED.name()};')
        row.addWidget(self.status_label, 1)

        self.age_label = QLabel('no data yet')
        self.age_label.setStyleSheet(f'color: {theme.MUTED.name()};')
        self.age_label.setToolTip('Age of the last engine snapshot')
        row.addWidget(self.age_label)
        return row

    def _build_staff_page(self, popups_enabled: bool) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)

        top = QHBoxLayout()
        self.map_widget = SkyMap(self.geometry)
        top.addWidget(self.map_widget, 3)

        right = QVBoxLayout()
        self.order_strip = OrderStrip()
        right.addWidget(self.order_strip, 2)
        self.alert_panel = AlertPanel(self.settings,
                                      popups_enabled=popups_enabled)
        right.addWidget(self.alert_panel, 3)
        right_widget = QWidget()
        right_widget.setLayout(right)
        right_widget.setMaximumWidth(440)
        top.addWidget(right_widget, 2)
        layout.addLayout(top, 3)

        self.mismatch_table = QTableWidget(0, 4)
        self.mismatch_table.setHorizontalHeaderLabels(
            ['Callsign', 'Radio leg', 'Track leg', 'Agree'])
        self.mismatch_table.verticalHeader().setVisible(False)
        self.mismatch_table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers)
        self.mismatch_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.Stretch)
        mismatch_box = QVBoxLayout()
        mismatch_title = QLabel('SAID VS HAPPENING')
        mismatch_title.setFont(theme.base_font(10, True))
        mismatch_title.setStyleSheet(f'color: {theme.MUTED.name()};')
        mismatch_box.addWidget(mismatch_title)
        mismatch_box.addWidget(self.mismatch_table)
        layout.addLayout(mismatch_box, 1)

        counters_box = QVBoxLayout()
        counters_title = QLabel('OPERATIONS')
        counters_title.setFont(theme.base_font(10, True))
        counters_title.setStyleSheet(f'color: {theme.MUTED.name()};')
        counters_box.addWidget(counters_title)
        grid = QGridLayout()
        self.counter_labels: dict[str, QLabel] = {}
        for index, (key, text) in enumerate(COUNTER_KEYS):
            grid_row, column = divmod(index, 3)
            grid.addWidget(QLabel(text), grid_row * 2, column)
            value = QLabel('0')
            value.setFont(theme.base_font(11, True))
            self.counter_labels[key] = value
            grid.addWidget(value, grid_row * 2 + 1, column)
        counters_box.addLayout(grid)
        counters_box.addStretch(1)
        layout.addLayout(counters_box, 1)
        return page

    # ------------------------------------------------------------------
    def apply_snapshot(self, snapshot: Snapshot) -> None:
        """Render one engine update (the only input of the staff view)."""
        self.last_snapshot = snapshot
        self._last_snapshot_monotonic = time.monotonic()
        self.map_widget.set_snapshot(snapshot)
        self.order_strip.set_snapshot(snapshot)
        self.alert_panel.update_snapshot(snapshot)
        self.pilot_view.apply_snapshot(snapshot)
        self.advisory_page.apply_snapshot(snapshot)
        self._refresh_mismatch(snapshot)
        self._refresh_counters(snapshot)
        self._update_age()

    # ------------------------------------------------------------------
    def _update_age(self) -> None:
        """Show how old the picture is, and flag it when it goes stale.

        A frozen picture is the most dangerous UI state: after a stop, a
        failure or a stall, the last snapshot stays on screen and looks live.
        The age and the STALE badge make that state explicit.
        """
        running = self.worker is not None and self.worker.isRunning()
        if self._last_snapshot_monotonic is None:
            self.age_label.setText('no data yet')
            self.age_label.setStyleSheet(f'color: {theme.MUTED.name()};')
            self.map_widget.set_stale(False, None)
            self.order_strip.set_stale(False, None)
            self.pilot_view.set_stale(False, None)
            self.advisory_page.set_stale(False, None)
            return
        age_s = max(0.0, time.monotonic() - self._last_snapshot_monotonic)
        stale = age_s > self.stale_after_s
        if stale:
            self.age_label.setText(f'STALE: no data for {age_s:.0f} s')
            self.age_label.setStyleSheet(f'color: {theme.WARNING.name()};')
        elif running:
            self.age_label.setText(f'data {age_s:.1f} s old')
            self.age_label.setStyleSheet(f'color: {theme.OK.name()};')
        else:
            self.age_label.setText(f'stream idle - last data {age_s:.0f} s ago')
            self.age_label.setStyleSheet(f'color: {theme.MUTED.name()};')
        self.map_widget.set_stale(stale, age_s)
        self.order_strip.set_stale(stale, age_s)
        self.pilot_view.set_stale(stale, age_s)
        self.advisory_page.set_stale(stale, age_s)

    def _refresh_mismatch(self, snapshot: Snapshot) -> None:
        rows = [(track.callsign, track.leg_hint or '', track.leg,
                 'yes' if track.leg_hint == track.leg else 'no')
                for track in snapshot.tracks if track.leg_hint]
        self.mismatch_table.setUpdatesEnabled(False)
        self.mismatch_table.setRowCount(len(rows))
        for row, values in enumerate(rows):
            for column, text in enumerate(values):
                item = QTableWidgetItem(text)
                if column == 3:
                    item.setForeground(theme.OK if text == 'yes'
                                       else theme.WARNING)
                self.mismatch_table.setItem(row, column, item)
        self.mismatch_table.setUpdatesEnabled(True)

    def _refresh_counters(self, snapshot: Snapshot) -> None:
        for key, label in self.counter_labels.items():
            value = snapshot.counters.get(key)
            label.setText('-' if value is None else str(value))

    # ------------------------------------------------------------------
    def start_simulation(self, *_qt_signal_args, duration_s: float = 1800.0,
                         seed: int = 0, headway_s: float = 90.0) -> None:
        """Start the background stream (returns immediately).

        ``*_qt_signal_args`` absorbs ``QPushButton.clicked(bool)``: without it
        Qt passes ``False`` as the first positional argument and the run length
        becomes zero. The button is wired through a lambda as well, so both
        paths are safe.
        """
        if self.worker is not None and self.worker.isRunning():
            return
        self.worker = StreamWorker(self.geometry.airport, self.settings,
                                   seed=seed, duration_s=duration_s,
                                   headway_s=headway_s)
        self.worker.snapshot_ready.connect(self.apply_snapshot)
        self.worker.progress.connect(self._on_progress)
        self.worker.status.connect(self._on_status)
        self.worker.failed.connect(self._on_failed)
        self.worker.finished_run.connect(self._on_finished)
        self.worker.finished.connect(self._on_thread_finished)
        self.start_button.setEnabled(False)
        self.stop_button.setEnabled(True)
        self.status_label.setText('starting simulation - receive only')
        self.worker.start()

    def stop_simulation(self, *_qt_signal_args) -> None:
        """Stop the background stream; safe to call at any time."""
        if self.worker is not None and self.worker.isRunning():
            self.worker.request_stop()
            self.worker.wait(3000)
        self.start_button.setEnabled(True)
        self.stop_button.setEnabled(False)

    def shutdown(self) -> None:
        """Stop the background thread (called when the window closes or quits)."""
        self.stop_simulation()
        self._update_age()

    # ------------------------------------------------------------------
    def _on_progress(self, simulated_s: int, duration_s: int) -> None:
        self.status_label.setText(
            f'simulated {simulated_s // 60:02d}:{simulated_s % 60:02d} / '
            f'{duration_s // 60:02d}:{duration_s % 60:02d} - receive only')

    def _on_status(self, text: str) -> None:
        self.status_label.setText(f'{text} - receive only, advisory only')

    def _on_failed(self, message: str) -> None:
        self.status_label.setText(f'error: {message}')

    def _on_finished(self, summary: dict) -> None:
        self.status_label.setText(
            f"finished - {summary.get('updates', 0)} updates, "
            f"{len(summary.get('landings', []))} landings, receive only")

    def _on_thread_finished(self) -> None:
        self.start_button.setEnabled(True)
        self.stop_button.setEnabled(False)
        self._update_age()

    def _on_mode_changed(self, index: int) -> None:
        self.pages.setCurrentIndex(index)
