"""Historical Statistics checks: queries read saved rows only, empty state exact.

Run: python tests/test_stats.py
"""

from __future__ import annotations

import ast
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from harness import Checker                                     # noqa: E402
from skynexius.engine import config as cfg                      # noqa: E402
from skynexius.engine.metrics import RunRecord, TruthView       # noqa: E402
from skynexius.engine.types import (FINAL, WARNING, Breakdown,   # noqa: E402
                                    OrderEntry, Snapshot, Track)
from skynexius.storage import Database, queries                 # noqa: E402


def frame(t_s: float, order=('A', 'B'), landings=(), alert=True) -> Snapshot:
    """One frame: two aircraft, an order, and optionally a spacing warning."""
    tracks = tuple(
        Track(name, name, False, 40.0, -75.0, 1000.0, 80.0, 90.0, 0.0,
              0.05, 0.0, t_s, leg=FINAL)
        for name in ('A', 'B'))
    entries = tuple(OrderEntry(index + 1, name, name, 60.0 + 20 * index, 5.0,
                               0.9) for index, name in enumerate(order))
    alerts = ()
    if alert:
        alerts = (Breakdown('spacing|A|B', 'spacing', WARNING, ('A', 'B'), 1.0,
                            gap_s=20.0, explanation='gap 20 s'),)
    return Snapshot(t_s=t_s, tracks=tracks, order=entries, pairs=(),
                    breakdowns=alerts, advisories=(),
                    landings=tuple(landings))


def record(model: str, seed: int) -> RunRecord:
    """The order starts wrong (B, A) and is corrected to the truth (A, B)."""
    frames = [frame(0.0, order=('B', 'A')),
              frame(2.0, order=('A', 'B'), landings=(('A', 2.0),)),
              frame(4.0, order=('A', 'B'), landings=(('B', 4.0),), alert=False)]
    return RunRecord(frames=frames, truth=TruthView({'A': 2.0, 'B': 4.0}),
                     settings=cfg.EngineSettings(), seed=seed,
                     source_kind='TEST', source_name='unit', model=model)


def seed_runs(path: Path) -> None:
    with Database(path) as db:
        db.save_run(record('physics', 0), frame_interval_s=2.0)
        db.save_run(record('rules', 1), frame_interval_s=2.0)


def check_empty(checker: Checker, path: Path) -> None:
    """Every query must return an empty structure, never a zero."""
    with Database(path) as db:
        checker.check('empty database has no metrics',
                      queries.has_metrics(db) is False)
        checker.check('empty comparison is empty',
                      queries.comparison(db) == {})
        checker.check('empty comparison rows is empty',
                      queries.comparison_rows(db) == [])
        checker.check('empty arrivals is empty',
                      queries.arrivals_by_period(db, 'day') == [])
        checker.check('empty departures is empty',
                      queries.departures_by_period(db, 'day') == [])
        checker.check('empty aircraft table is empty',
                      queries.aircraft_table(db) == [])
        summary = queries.summary(db)
        checker.check('empty summary counts are zero',
                      summary['runs'] == 0 and summary['hours'] == 0.0
                      and summary['landings'] == 0, str(summary))
        checker.check('the empty message is the exact required text',
                      queries.EMPTY_MESSAGE
                      == 'No data yet - run Model Testing')


def check_stored(checker: Checker, path: Path) -> None:
    """Two saved runs: numbers come back exactly as stored."""
    with Database(path) as db:
        checker.check('saved runs make has_metrics true',
                      queries.has_metrics(db) is True)
        stored = db.metrics_for(1)
        accuracy = queries.metric_by_model(db, 'landing_order_accuracy')
        checker.check('per-model accuracy matches the stored value',
                      accuracy['physics']['mean']
                      == round(stored['landing_order_accuracy'], 3),
                      f"{accuracy['physics']['mean']} vs "
                      f"{stored['landing_order_accuracy']}")
        checker.check('per-model accuracy counts the runs',
                      accuracy['physics']['n'] == 1
                      and accuracy['rules']['n'] == 1)
        table = queries.comparison(db)
        checker.check('comparison covers both models',
                      sorted(table) == ['physics', 'rules'], str(sorted(table)))
        checker.check('comparison carries recall per model',
                      table['physics']['breakdown_recall']['mean']
                      == round(stored['breakdown_recall'], 3))
        rows = queries.comparison_rows(db)
        checker.check('comparison rows are one per model',
                      len(rows) == 2 and rows[0]['model'] == 'physics')
        checker.check('comparison row keeps metric counts',
                      rows[0]['landing_order_accuracy_n'] == 1)
        checker.check('order accuracy group has both accuracies and tau',
                      set(queries.order_accuracy(db)['physics'])
                      == {'landing_order_accuracy',
                          'landing_order_accuracy_common', 'kendall_tau'})
        checker.check('quality group has both metrics',
                      set(queries.breakdown_quality(db)['physics'])
                      == {'breakdown_precision', 'breakdown_recall'})
        checker.check('timing group has both metrics',
                      set(queries.timing(db)['physics'])
                      == {'warning_lead_time_s', 'false_alerts_per_hour'})

        arrivals = queries.arrivals_by_period(db, 'day')
        checker.check('arrivals group by creation day',
                      len(arrivals) == 1 and arrivals[0]['arrivals'] == 4,
                      str(arrivals))
        checker.check('arrivals count both runs', arrivals[0]['runs'] == 2)
        all_time = queries.arrivals_by_period(db, 'all')
        checker.check('all-time period is one bucket',
                      len(all_time) == 1
                      and all_time[0]['period'] == 'all time')
        departures = queries.departures_by_period(db, 'day')
        checker.check('no departure legs means zero departures',
                      departures[0]['departures'] == 0, str(departures))

        aircraft = queries.aircraft_table(db)
        checker.check('aircraft table aggregates both aircraft',
                      [row['callsign'] for row in aircraft] == ['A', 'B'])
        checker.check('aircraft table counts landings',
                      all(row['landings'] == 2 for row in aircraft),
                      str(aircraft))
        checker.check('aircraft table can be limited to one run',
                      len(queries.aircraft_table(db, run_id=1)) == 2)

        summary = queries.summary(db)
        checker.check('summary counts saved runs',
                      summary['runs'] == 2
                      and summary['runs_with_metrics'] == 2, str(summary))
        checker.check('summary lists the models',
                      summary['models'] == ['physics', 'rules'])
        checker.check('summary counts landings',
                      summary['landings'] == 4, str(summary))

        try:
            queries.arrivals_by_period(db, 'hour')
            checker.check('unknown period is rejected', False)
        except ValueError:
            checker.check('unknown period is rejected', True)


def check_unscored_run(checker: Checker, path: Path) -> None:
    """A run saved without truth must not be counted as scored."""
    with Database(path) as db:
        db.save_run(RunRecord(frames=[frame(1.0, landings=(('A', 2.0),))],
                              truth=None,
                              settings=cfg.EngineSettings(),
                              source_kind='TEST', model='physics'))
        summary = queries.summary(db)
    checker.check('a run without truth is still counted as a run',
                  summary['runs'] == 3, str(summary))
    checker.check('a run without truth is not counted as scored',
                  summary['runs_with_metrics'] == 2, str(summary))


def check_layering(checker: Checker) -> None:
    """The statistics module must not reach into the engine."""
    source = (ROOT / 'skynexius' / 'storage' / 'queries.py').read_text()
    tree = ast.parse(source)
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            imported.add(node.module or '')
        elif isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
    engine_imports = [name for name in imported if 'engine' in name]
    checker.check('queries import no engine module',
                  engine_imports == [], str(engine_imports))
    relative = [name for name in imported if name.startswith('.')]
    checker.check('queries import only storage relatives',
                  all(name in ('.db', '.schema', '.export', '.queries')
                      for name in relative), str(relative))


def main() -> int:
    checker = Checker('STATS')
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / 'stats.sqlite3'
        check_empty(checker, path)
        seed_runs(path)
        check_stored(checker, path)
        check_unscored_run(checker, path)
    check_layering(checker)
    return checker.finish()


if __name__ == '__main__':
    raise SystemExit(main())
