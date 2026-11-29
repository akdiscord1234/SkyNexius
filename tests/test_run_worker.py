"""Model Testing worker: saves one run, refuses to save a cancelled one.

Run:  python tests/test_run_worker.py
"""

from __future__ import annotations

import os
import sys
import tempfile
import threading
import time
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PyQt6.QtCore import QCoreApplication, Qt           # noqa: E402

from harness import Checker                             # noqa: E402
from skynexius.engine.metrics import TruthView          # noqa: E402
from skynexius.sources.sensor import SensorSettings     # noqa: E402
from skynexius.sources.sim_source import SimSource      # noqa: E402
from skynexius.storage import Database                  # noqa: E402
from skynexius.workers import ModelTestWorker           # noqa: E402

APP = QCoreApplication.instance() or QCoreApplication([])


def main() -> int:
    checker = Checker('MODEL TEST WORKER')
    check = checker.check
    base_threads = threading.active_count()

    with tempfile.TemporaryDirectory() as folder:
        db_path = Path(folder) / 'runs.sqlite3'
        source = SimSource(seed=2, duration_s=60.0, headway_s=30.0)
        worker = ModelTestWorker(source, None, db_path, seed=2)
        saved, failed, progress, statuses = [], [], [], []
        worker.run_saved.connect(saved.append,
                                 Qt.ConnectionType.DirectConnection)
        worker.failed.connect(failed.append,
                              Qt.ConnectionType.DirectConnection)
        worker.progress.connect(lambda a, b: progress.append(a),
                                Qt.ConnectionType.DirectConnection)
        worker.status.connect(statuses.append,
                              Qt.ConnectionType.DirectConnection)
        worker.start()
        worker.wait(15000)

        check('the worker finishes', worker.isFinished())
        check('the worker reports no failure', failed == [], f'-> {failed}')
        check('exactly one run is saved', saved == [1], f'-> {saved}')
        check('progress is reported', len(progress) >= 2,
              f'-> {progress[:4]}')
        check('the status sequence ends with finished',
              statuses and statuses[-1] == 'finished', f'-> {statuses}')

        with Database(db_path) as database:
            run = database.run(1)
            check('provenance comes from the source',
                  run['source_kind'] == 'SIM' and run['seed'] == 2
                  and run['model'] == 'physics', f'-> {run["source_kind"]}')
            check('missing truth is recorded honestly',
                  run['status'] == 'no_truth', f'-> {run["status"]}')
            check('frames are stored', len(database.frames(1)) > 0)

        # A callable truth is resolved *after* the run. The simulation's own
        # landings are only known once it has finished, so the worker must
        # accept a factory and score the run against it.
        scored_path = Path(folder) / 'scored.sqlite3'
        scored_source = SimSource(
            seed=5, duration_s=400.0, headway_s=60.0,
            sensor_settings=SensorSettings(adsb_fraction=1.0,
                                           silent_fraction=0.0))
        scored = ModelTestWorker(
            scored_source,
            lambda: TruthView(landings=scored_source.truth_landings(),
                              source='simulation'),
            scored_path, seed=5)
        scored_saved, scored_failed = [], []
        scored.run_saved.connect(scored_saved.append,
                                 Qt.ConnectionType.DirectConnection)
        scored.failed.connect(scored_failed.append,
                              Qt.ConnectionType.DirectConnection)
        scored.start()
        scored.wait(30000)
        check('a callable truth is resolved after the run',
              scored.isFinished() and scored_failed == [],
              f'-> finished={scored.isFinished()} failed={scored_failed}')
        check('a scored simulation run is saved', scored_saved == [1],
              f'-> {scored_saved}')
        with Database(scored_path) as database:
            run = database.run(1)
            metrics = database.metrics_for(1)
            check('the scored run is not no_truth',
                  run['status'] == 'ok', f'-> {run["status"]}')
            check('the scored run stores an accuracy',
                  'landing_order_accuracy' in metrics,
                  f'-> {sorted(metrics)}')
            check('the scored run stores its observed landings',
                  len(database.truth_landings(1)) >= 2,
                  f'-> {database.truth_landings(1)}')

        cancel_path = Path(folder) / 'cancel.sqlite3'
        slow = SimSource(seed=3, duration_s=36000.0, headway_s=60.0)
        cancelled = ModelTestWorker(slow, None, cancel_path, seed=3)
        cancel_statuses = []
        cancelled.status.connect(cancel_statuses.append,
                                 Qt.ConnectionType.DirectConnection)
        cancelled.start()
        time.sleep(0.05)
        cancelled.request_stop()
        check('a cancelled worker stops', cancelled.wait(5000))
        check('a cancelled worker reports cancelled',
              'cancelled' in cancel_statuses, f'-> {cancel_statuses}')
        database = Database(cancel_path)
        try:
            check('a cancelled run is not saved', database.has_data() is False)
        finally:
            database.close()

    check('no worker thread leaks', threading.active_count() <= base_threads,
          f'-> {base_threads} vs {threading.active_count()}')
    return checker.finish()


if __name__ == '__main__':
    sys.exit(main())
