"""Headless UI checks: window, map, order strip, alerts, worker.

Run:  python tests/test_ui_smoke.py

Everything is rendered offscreen; pop-ups and the warning beep are disabled so
the test never opens a window or makes a sound.
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PyQt6.QtCore import Qt                               # noqa: E402
from PyQt6.QtGui import QImage                            # noqa: E402
from PyQt6.QtWidgets import QApplication, QLabel          # noqa: E402

from harness import Checker                                 # noqa: E402
from skynexius.engine import config as cfg                   # noqa: E402
from skynexius.engine.airport import PatternGeometry         # noqa: E402
from skynexius.engine.types import (BASE, DOWNWIND, FINAL,   # noqa: E402
                                    WARNING, Breakdown, OrderEntry,
                                    Snapshot, Track)
from skynexius.ui.main_window import MainWindow              # noqa: E402
from skynexius.workers import StreamWorker                   # noqa: E402

GEOMETRY = PatternGeometry(cfg.get_airport(), cfg.EngineSettings())
LAT_FINAL, LON_FINAL = GEOMETRY.to_latlon(
    (-GEOMETRY.u[0] * 0.6, -GEOMETRY.u[1] * 0.6))
LAT_DOWNWIND, LON_DOWNWIND = GEOMETRY.to_latlon(GEOMETRY.abeam)


def snapshot(t_s: float = 10.0, breakdown_id: str = 'spacing|N2|N1',
             severity: str = WARNING) -> Snapshot:
    tracks = (
        Track('N1', 'N1', False, LAT_FINAL, LON_FINAL,
              GEOMETRY.elevation_ft + 190.0, 70.0, GEOMETRY.heading_deg,
              -400.0, 0.05, 0.0, t_s, leg=FINAL, leg_confidence=1.0,
              leg_hint=BASE, eta_s=t_s + 30.0, eta_sigma_s=8.0),
        Track('GHOST:N2', 'N2', True, LAT_DOWNWIND, LON_DOWNWIND,
              GEOMETRY.pattern_alt_ft, 90.0,
              (GEOMETRY.heading_deg + 180.0) % 360.0, 0.0, 0.8, 0.0, t_s,
              leg=DOWNWIND, leg_confidence=0.9, leg_hint=DOWNWIND,
              eta_s=t_s + 120.0, eta_sigma_s=20.0),
    )
    order = (OrderEntry(1, 'N1', 'N1', t_s + 30.0, 8.0, 0.91),
             OrderEntry(2, 'GHOST:N2', 'N2', t_s + 120.0, 20.0, 0.62))
    breakdowns = (Breakdown(breakdown_id, 'spacing', severity,
                            ('N2', 'N1'), t_s, gap_s=42.0,
                            explanation='predicted gap 42 s, minimum 60 s'),)
    return Snapshot(t_s=t_s, tracks=tracks, order=order,
                    breakdowns=breakdowns,
                    counters={'updates': 10, 'landings': 1, 'ghosts': 1,
                              'merges': 0, 'identity_conflicts': 0,
                              'order_flips': 2, 'breakdowns': 3},
                    runway_free_at_s=t_s + 20.0)


def map_colours(widget) -> int:
    image = widget.grab().toImage().convertToFormat(
        QImage.Format.Format_ARGB32)
    seen = set()
    for x in range(0, max(1, image.width()), 5):
        for y in range(0, max(1, image.height()), 5):
            seen.add(image.pixel(x, y))
    return len(seen)


def main() -> int:
    checker = Checker('UI SMOKE')
    check = checker.check
    app = QApplication.instance() or QApplication([])

    _db_folder = tempfile.TemporaryDirectory()
    window = MainWindow(
        popups_enabled=False,
        db_path=Path(_db_folder.name) / 'ui_smoke.sqlite3')
    window.resize(1200, 800)
    window.show()
    app.processEvents()
    window.home.alert_panel.sound_enabled = False

    names = [window.tabs.tabText(index)
             for index in range(window.tabs.count())]
    check('four tabs exist', names == ['Home', 'Historical Statistics',
                                       'Model Testing', 'Settings'],
          f'-> {names}')
    check('Home offers the three modes',
          window.home.mode_combo.count() == 3)
    settings_text = ' '.join(label.text()
                             for label in window.tabs.widget(3)
                             .findChildren(QLabel))
    check('the Settings tab names its settings file',
          'Settings file:' in settings_text, f'-> {settings_text}')
    check('the statistics tab is the real widget',
          window.tabs.widget(1) is window.stats)
    check('an empty statistics tab shows the required message',
          window.stats.summary_label.text()
          == 'No data yet - run Model Testing',
          f'-> {window.stats.summary_label.text()}')
    check('the Model Testing tab is wired',
          window.testing.dataset_combo.count() >= 1
          and window.testing.model_checks['physics'].isChecked())
    check('map starts empty', window.home.map_widget.snapshot is None)
    check('the empty map paints', map_colours(window.home.map_widget) > 1)

    window.home.apply_snapshot(snapshot())
    strip = window.home.order_strip.table
    check('order strip shows both aircraft', strip.rowCount() == 2,
          f'-> {strip.rowCount()}')
    check('order strip ranks the leader first',
          strip.item(0, 1).text() == 'N1'
          and strip.item(1, 1).text() == 'N2')
    check('order strip shows the confidence',
          strip.item(0, 4).text() == '0.91',
          f'-> {strip.item(0, 4).text()}')
    check('order strip shows the gap to the leader',
          strip.item(1, 5).text() == '90', f'-> {strip.item(1, 5).text()}')
    mismatch = window.home.mismatch_table
    check('said-vs-happening lists the radio calls', mismatch.rowCount() == 2,
          f'-> {mismatch.rowCount()}')
    check('said-vs-happening flags the disagreement',
          mismatch.item(0, 3).text() == 'no'
          and mismatch.item(1, 3).text() == 'yes')
    check('operations counter shows landings',
          window.home.counter_labels['landings'].text() == '1')

    panel = window.home.alert_panel
    check('a warning raises one pop-up', panel.popup_count == 1,
          f'-> {panel.popup_count}')
    check('a warning makes one sound', panel.sound_count == 1,
          f'-> {panel.sound_count}')
    check('the alert log shows the warning', panel.table.rowCount() == 1
          and panel.table.item(0, 1).text() == WARNING)

    window.home.apply_snapshot(snapshot(t_s=11.0))
    check('the same warning does not pop again', panel.popup_count == 1,
          f'-> {panel.popup_count}')

    panel.table.selectRow(0)
    panel.ack_button.click()
    check('acknowledge marks the alert',
          panel.controller.rows()[0].state == 'acked')
    check('an acknowledged alert stays in the log',
          panel.table.rowCount() == 1)

    window.home.apply_snapshot(snapshot(t_s=12.0, breakdown_id='runway|N1'))
    check('a new warning pops again', panel.popup_count == 2,
          f'-> {panel.popup_count}')
    panel.table.selectRow(0)
    panel.snooze_button.click()
    check('snooze marks the alert',
          panel.controller.rows()[0].state == 'snoozed',
          f'-> {panel.controller.rows()[0].state}')

    check('the map draws traffic and chrome',
          map_colours(window.home.map_widget) > 8,
          f'-> {map_colours(window.home.map_widget)} colours')
    check('the rail is always visible in the status bar',
          'RECEIVE ONLY' in window.receive_label.text())

    # --- data age and staleness (audit condition 2) ------------------------
    home = window.home
    home.apply_snapshot(snapshot(t_s=13.0))
    check('fresh data shows its age',
          'data' in home.age_label.text().lower()
          and 'stale' not in home.age_label.text().lower(),
          f'-> {home.age_label.text()}')
    home._last_snapshot_monotonic -= 10.0
    home._update_age()
    check('stale data is flagged in the header',
          'STALE' in home.age_label.text(), f'-> {home.age_label.text()}')
    check('stale data is flagged on the map', home.map_widget.stale is True)
    check('stale data is flagged on the order strip',
          home.order_strip.stale is True
          and home.order_strip.stale_label.isVisible())
    check('the map renders the stale badge', map_colours(home.map_widget) > 8)
    home._last_snapshot_monotonic = time.monotonic()
    home._update_age()
    check('fresh data clears the stale flag',
          home.map_widget.stale is False and home.order_strip.stale is False
          and not home.order_strip.stale_label.isVisible())

    started = time.monotonic()
    window.home.last_snapshot = None
    window.home.start_button.click()
    elapsed = time.monotonic() - started
    check('the Start button does not block the UI', elapsed < 0.5,
          f'-> {elapsed:.3f} s')
    check('the Start button uses the configured run length',
          window.home.worker is not None
          and window.home.worker.duration_s == 1800.0,
          f'-> {None if window.home.worker is None else window.home.worker.duration_s}')
    deadline = time.monotonic() + 3.0
    while (time.monotonic() < deadline
           and not window.home.worker.isRunning()):
        app.processEvents()
        time.sleep(0.005)
    check('the stream runs in its own thread',
          window.home.worker is not None and window.home.worker.isRunning())
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline:
        snapshot_now = window.home.last_snapshot
        if snapshot_now is not None and snapshot_now.t_s > 0.0:
            break
        app.processEvents()
        time.sleep(0.01)
    check('the UI receives snapshots from the worker thread',
          window.home.last_snapshot is not None
          and window.home.last_snapshot.t_s > 0.0,
          f'-> {None if window.home.last_snapshot is None else window.home.last_snapshot.t_s}')
    updates = window.home.worker.engine.counters['updates']
    check('the stream keeps producing updates', updates >= 2,
          f'-> {updates} updates')
    check('a running stream is not marked stale',
          'STALE' not in window.home.age_label.text(),
          f'-> {window.home.age_label.text()}')
    window.home.stop_button.click()
    check('the Stop button ends the thread',
          window.home.worker is None or window.home.worker.isFinished())

    received = []
    worker = StreamWorker(cfg.get_airport(), cfg.EngineSettings(), seed=1,
                          duration_s=20.0, wall_ms=0, emit_every=1)
    worker.snapshot_ready.connect(
        received.append, Qt.ConnectionType.DirectConnection)
    worker.start()
    worker.wait(10000)
    app.processEvents()
    check('the worker finishes', worker.isFinished())
    check('the worker emits snapshots', len(received) >= 10,
          f'-> {len(received)}')
    check('the worker advances simulated time',
          bool(received) and received[-1].t_s > 0.0)

    window.close()
    app.processEvents()
    return checker.finish()


if __name__ == '__main__':
    sys.exit(main())
