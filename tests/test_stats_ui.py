"""Historical Statistics tab checks: empty state, charts, saved-run refresh.

Run:  python tests/test_stats_ui.py

Everything renders offscreen; no window is opened.
"""

from __future__ import annotations

import ast
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PyQt6.QtWidgets import QApplication                        # noqa: E402

from harness import Checker                                     # noqa: E402
from skynexius.engine import config as cfg                      # noqa: E402
from skynexius.engine.metrics import RunRecord, TruthView       # noqa: E402
from skynexius.engine.types import (FINAL, Breakdown, OrderEntry,  # noqa: E402
                                    Snapshot, Track)
from skynexius.storage import Database, queries                 # noqa: E402
from skynexius.ui.main_window import MainWindow                 # noqa: E402
from skynexius.ui.stats_tab import StatsTab                     # noqa: E402

APP = QApplication.instance() or QApplication([])


def frame(order, landings=(), alert=True) -> Snapshot:
    tracks = tuple(Track('A' if i == 0 else 'B', 'A' if i == 0 else 'B',
                         False, 40.0, -75.0, 1000.0, 70.0, 90.0, 0.0, 0.05,
                         0.0, 1.0)
                  for i in range(2))
    entries = tuple(OrderEntry(i + 1, name, name, 60.0 + 60.0 * i, 5.0, 0.9)
                    for i, name in enumerate(order))
    alerts = (Breakdown('spacing|A|B', 'spacing', 'warning', ('A', 'B'), 1.0,
                        gap_s=40.0),) if alert else ()
    return Snapshot(t_s=1.0, tracks=tracks, order=entries, pairs=(),
                    breakdowns=alerts, advisories=(), landings=landings)


def save_run(path: Path, model: str) -> None:
    record = RunRecord(frames=[frame(('B', 'A')),
                               frame(('A', 'B'), landings=(('A', 2.0),)),
                               frame(('A', 'B'), landings=(('B', 3.0),),
                                     alert=False)],
                       truth=TruthView({'A': 2.0, 'B': 3.0}),
                       settings=cfg.EngineSettings(), source_kind='TEST',
                       model=model)
    with Database(path) as db:
        db.save_run(record, frame_interval_s=1.0)


def check_empty_tab(checker: Checker, path: Path) -> None:
    """With no saved runs every panel shows the exact empty text."""
    tab = StatsTab(db_path=path)
    checker.check('the empty tab shows the required message in the header',
                  tab.summary_label.text() == queries.EMPTY_MESSAGE,
                  tab.summary_label.text())
    panels = [tab.order_panel, tab.quality_panel, tab.timing_panel,
              tab.traffic_panel, tab.adoption_panel]
    for panel in panels:
        checker.check(f'panel "{panel.title()}" is empty',
                      panel.stack.currentWidget() is panel.empty)
        checker.check(f'panel "{panel.title()}" shows the exact message',
                      panel.empty.text() == queries.EMPTY_MESSAGE)
    checker.check('the aircraft table is hidden when empty',
                  tab.aircraft_table.isHidden())
    checker.check('the aircraft empty label is shown',
                  not tab.aircraft_empty.isHidden())
    tab.deleteLater()


def check_filled_tab(checker: Checker, path: Path) -> None:
    """With saved runs every panel draws from stored numbers."""
    tab = StatsTab(db_path=path)
    summary = tab.summary_label.text()
    checker.check('the header counts the saved runs', '2 saved run(s)' in summary,
                  summary)
    checker.check('the header is no longer the empty message',
                  summary != queries.EMPTY_MESSAGE)
    for panel in (tab.order_panel, tab.quality_panel, tab.timing_panel,
                  tab.traffic_panel):
        checker.check(f'panel "{panel.title()}" shows a chart',
                      panel.stack.currentWidget() is panel.canvas)
        checker.check(f'panel "{panel.title()}" drew something',
                      any(len(axis.patches) > 0 for axis in panel.figure.axes))
    checker.check('the adoption panel stays empty without an adoption run',
                  tab.adoption_panel.stack.currentWidget()
                  is tab.adoption_panel.empty)
    checker.check('the aircraft table lists saved aircraft',
                  tab.aircraft_table.rowCount() == 2,
                  f'{tab.aircraft_table.rowCount()} rows')
    checker.check('the aircraft table is visible with data',
                  not tab.aircraft_table.isHidden())
    labels = [label.get_text()
              for label in tab.order_panel.figure.axes[0].get_xticklabels()]
    checker.check('chart labels carry the run count',
                  bool(labels) and all('n=' in label for label in labels),
                  str(labels))
    legend = [text.get_text()
              for text in tab.order_panel.figure.axes[0].get_legend().get_texts()]
    checker.check('the order chart shows both accuracies',
                  any('complete' in text for text in legend)
                  and any('known aircraft' in text for text in legend),
                  str(legend))
    tab.deleteLater()


def check_adoption_panel(checker: Checker, path: Path) -> None:
    """A stored adoption run makes the adoption panel draw its curve."""
    from skynexius.adoption import run_adoption, save_adoption
    with Database(path) as db:
        save_adoption(db, run_adoption(seed=1, arrivals=60))
    tab = StatsTab(db_path=path)
    checker.check('the adoption panel shows a chart after an adoption run',
                  tab.adoption_panel.stack.currentWidget()
                  is tab.adoption_panel.canvas)
    labels = [label.get_text() for label
              in tab.adoption_panel.figure.axes[0].get_xticklabels()]
    checker.check('the adoption chart labels every level',
                  labels == ['0%', '25%', '50%', '75%', '100%'], str(labels))
    tab.deleteLater()


def check_period_switch(checker: Checker, path: Path) -> None:
    """Changing the period re-reads the saved runs."""
    tab = StatsTab(db_path=path)
    tab.period.setCurrentText('all')
    checker.check('the period selector re-reads the saved runs',
                  tab.traffic_panel.stack.currentWidget() is tab.traffic_panel.canvas)
    labels = [item.get_text() for item
              in tab.traffic_panel.figure.axes[0].get_xticklabels()]
    checker.check('the all-time period shows one bucket',
                  labels == ['all time'], str(labels))
    tab.deleteLater()


def check_window(checker: Checker, path: Path) -> None:
    """The main window carries the real statistics tab and refreshes on switch."""
    window = MainWindow(popups_enabled=False, db_path=path)
    checker.check('the window has four tabs', window.tabs.count() == 4)
    checker.check('the statistics tab is the real widget',
                  window.tabs.widget(1) is window.stats)
    window.tabs.setCurrentIndex(1)
    checker.check('switching to statistics refreshes it',
                  window.stats.summary_label.text() != queries.EMPTY_MESSAGE)
    window.close()
    window.deleteLater()


def check_layering(checker: Checker) -> None:
    """The statistics tab may import storage, never the engine."""
    source = (ROOT / 'skynexius' / 'ui' / 'stats_tab.py').read_text()
    tree = ast.parse(source)
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            imported.add(node.module or '')
        elif isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
    offenders = [name for name in imported if 'engine' in name]
    checker.check('the statistics tab imports no engine module',
                  offenders == [], str(offenders))
    checker.check('the statistics tab imports the storage queries',
                  any('storage' in name for name in imported), str(imported))


def main() -> int:
    checker = Checker('STATS-UI')
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / 'stats.sqlite3'
        check_empty_tab(checker, path)
        save_run(path, 'physics')
        save_run(path, 'rules')
        check_filled_tab(checker, path)
        check_period_switch(checker, path)
        check_adoption_panel(checker, path)
        check_window(checker, path)
    check_layering(checker)
    return checker.finish()


if __name__ == '__main__':
    raise SystemExit(main())
