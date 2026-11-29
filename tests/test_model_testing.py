"""Model Testing tab: dataset discovery, queue, run, honest report.

Run:  python tests/test_model_testing.py
"""

from __future__ import annotations

import csv
import io
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PyQt6.QtGui import QImage                              # noqa: E402
from PyQt6.QtWidgets import QApplication                    # noqa: E402

from harness import Checker                                 # noqa: E402
from skynexius.engine import config as cfg                  # noqa: E402
from skynexius.engine.models import get_model               # noqa: E402
from skynexius.sources.datasets import available_datasets   # noqa: E402
from skynexius.storage import Database                      # noqa: E402
from skynexius.ui.testing_tab import ModelTestingTab        # noqa: E402

APP = QApplication.instance() or QApplication([])
AIRPORT = cfg.get_airport()


def write_dataset(directory: Path, name: str = 'day.csv') -> Path:
    """Two aircraft on final, A lands before B; TrajAir column names."""
    lines = ['time,callsign,lat,lon,alt_ft,gs_kt,trk_deg,on_ground']
    for t_s in range(0, 61, 5):
        for callsign, start_nm in (('N1', 3.0), ('N2', 3.6)):
            distance = max(0.2, start_nm - 0.05 * t_s)
            altitude = AIRPORT.elevation_ft + max(60.0, 318.0 * distance)
            lines.append(
                f'{t_s},{callsign},{AIRPORT.threshold_lat_deg + distance / 60.0},'
                f'{AIRPORT.threshold_lon_deg},{altitude:.0f},70,226,0')
    path = directory / name
    path.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    return path


def spin_until(app: QApplication, condition, timeout: float = 20.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        app.processEvents()
        if condition():
            return True
        time.sleep(0.01)
    return False


def main() -> int:
    checker = Checker('MODEL TESTING TAB')
    check = checker.check

    with tempfile.TemporaryDirectory() as folder:
        folder = Path(folder)
        write_dataset(folder)
        (folder / 'broken.csv').write_text('a,b\n1,2\n', encoding='utf-8')
        (folder / 'notes.txt').write_text('not a dataset', encoding='utf-8')

        choices = available_datasets([folder])
        check('only existing, readable datasets are offered',
              len(choices) == 2 and choices[0].kind == 'SIM'
              and choices[1].kind == 'REPLAY',
              f'-> {[choice.label for choice in choices]}')
        check('the file label carries aircraft and duration',
              '2 aircraft' in choices[1].label, choices[1].label)

        db_path = folder / 'runs.sqlite3'
        tab = ModelTestingTab(db_path=db_path,
                              dataset_directories=[folder])
        tab.show()
        APP.processEvents()
        check('the tab starts with an honest empty state',
              'No data yet - run Model Testing' in tab.report.toPlainText()
              and tab.table.rowCount() == 0)
        check('the ML model is offered only when a model was trained',
              'ml' in tab.model_checks
              and tab.model_checks['ml'].isEnabled()
              == bool(get_model('ml').available()))
        check('exports refuse without a selected run',
              tab.export_csv(folder / 'none.csv') is None
              and tab.export_png(folder / 'none.png') is None)

        tab.model_checks['rules'].setChecked(True)
        tab.seeds.setValue(2)
        check('the queue is one run per model and seed',
              len(tab.build_queue()) == 4,
              f'-> {len(tab.build_queue())}')
        tab.model_checks['rules'].setChecked(False)
        tab.seeds.setValue(1)

        tab.dataset_combo.setCurrentIndex(1)      # the recorded file
        started = time.monotonic()
        tab.run_button.click()
        elapsed = time.monotonic() - started
        check('starting an experiment does not block the UI', elapsed < 0.5,
              f'-> {elapsed:.3f} s')
        finished = spin_until(
            APP, lambda: tab.table.rowCount() == 1
            and tab.worker is not None and tab.worker.isFinished())
        check('the experiment finishes and saves one run', finished,
              f'-> rows={tab.table.rowCount()}')
        check('the run is listed with its model and seed',
              tab.table.item(0, 1).text() == 'physics'
              and tab.table.item(0, 2).text() == '0')
        check('the report shows stored accuracy',
              'landing_order_accuracy' in tab.report.toPlainText(),
              tab.report.toPlainText()[:80])
        check('the report shows the run as ok',
              'status        ok' in tab.report.toPlainText())
        with Database(db_path) as database:
            run = database.run(1)
            stored_frames = len(database.frames(1))
            stored_metrics = database.metrics_for(1)
            check('provenance records the dataset file',
                  run['source_kind'] == 'REPLAY'
                  and run['dataset_hash'] != '', str(run['source_kind']))
        check('stored frames load into the replay',
              len(tab.replay.frames) == stored_frames
              and stored_frames > 0
              and tab.replay.slider.maximum() == stored_frames - 1,
              f'-> {len(tab.replay.frames)} vs {stored_frames}')
        check('the replay map shows a stored frame',
              tab.replay.map.snapshot is not None)
        tab.replay.play_button.click()
        check('play starts the transport', tab.replay.timer.isActive())
        before = tab.replay.index
        tab.replay._tick()
        check('the transport advances one frame',
              tab.replay.index == (before + 1) % len(tab.replay.frames))
        tab.replay.toggle()
        check('pause stops the transport', not tab.replay.timer.isActive())

        csv_path = folder / 'report.csv'
        png_path = folder / 'report.png'
        check('the tab exports the selected report as CSV',
              tab.export_csv(csv_path) is not None
              and 'landing_order_accuracy' in csv_path.read_text('utf-8'))
        check('the tab exports the selected report as PNG',
              tab.export_png(png_path) is not None
              and png_path.exists() and png_path.stat().st_size > 5000,
              f'-> {png_path.stat().st_size if png_path.exists() else 0}')

        metric_rows = {}
        for row in csv.reader(io.StringIO(csv_path.read_text('utf-8'))):
            if row and row[0] == 'metric':
                metric_rows[row[1]] = float(row[2])
        with Database(db_path) as database:
            stored_accuracy = database.metrics_for(1).get(
                'landing_order_accuracy')
        check('the exported CSV carries the stored accuracy',
              stored_accuracy is not None
              and metric_rows.get('landing_order_accuracy') == stored_accuracy,
              f'-> csv={metric_rows.get("landing_order_accuracy")} '
              f'stored={stored_accuracy}')

        tab.dataset_combo.setCurrentIndex(0)      # simulation, no truth
        tab.minutes.setValue(1)
        tab.run_button.click()
        spin_until(APP, lambda: tab.table.rowCount() == 2
                   and tab.worker is not None and tab.worker.isFinished())
        check('two experiments are kept side by side',
              tab.table.rowCount() == 2, f'-> {tab.table.rowCount()}')
        no_truth_text = tab.report.toPlainText()
        check('a run without truth is labelled and has no accuracy',
              'status        no_truth' in no_truth_text
              and 'no observed landing order' in no_truth_text
              and 'landing_order_accuracy' not in no_truth_text,
              no_truth_text[:120])

        tab.shutdown()
        tab.close()

    return checker.finish()


if __name__ == '__main__':
    sys.exit(main())
