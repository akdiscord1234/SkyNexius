"""Export checks: CSV and PNG carry exactly the stored report values.

Run:  python tests/test_export.py
"""

from __future__ import annotations

import csv
import io
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from harness import Checker                                 # noqa: E402
from skynexius.export import (build_report_figure, report_csv_text,  # noqa: E402
                              write_report_csv, write_report_png)


def report(with_metrics: bool = True) -> dict:
    run = {'id': 7, 'created_utc': '2026-11-28T12:00:00+00:00',
           'engine_version': '0.1.1', 'git_commit': 'abc1234',
           'source_name': 'swap.csv', 'source_kind': 'REPLAY',
           'dataset_path': 'data/trajair/swap.csv',
           'dataset_hash': 'deadbeefcafe', 'seed': 0, 'model': 'physics',
           'status': 'ok' if with_metrics else 'no_truth',
           'settings_hash': '1234567890abcdef', 'frames': 161,
           'hours': 0.044}
    metrics = ([{'model': 'physics', 'metric': 'landing_order_accuracy',
                 'value': 0.769, 'unit': 'fraction', 'n': 121},
                {'model': 'physics', 'metric': 'breakdown_precision',
                 'value': 1.0, 'unit': 'fraction', 'n': 121},
                {'model': 'physics', 'metric': 'breakdown_recall',
                 'value': 1.0, 'unit': 'fraction', 'n': 121}]
               if with_metrics else
               [{'model': 'physics', 'metric': 'frames_total',
                 'value': 161.0, 'unit': 'count', 'n': None}])
    return {'run': run, 'metrics': metrics,
            'landings': [{'callsign': 'N1', 't_s': 104.0}],
            'alerts': [{'breakdown_id': 'spacing|N2|N1'}],
            'aircraft': [{'callsign': 'N1'}, {'callsign': 'N2'}]}


def main() -> int:
    checker = Checker('EXPORT')
    check = checker.check

    text = report_csv_text(report())
    rows = list(csv.reader(io.StringIO(text)))
    check('the CSV has a header', rows[0] == ['section', 'key', 'value',
                                              'unit'])
    metric_rows = {row[1]: row for row in rows if row[0] == 'metric'}
    check('the CSV carries the stored accuracy exactly',
          metric_rows['landing_order_accuracy'][2] == '0.769'
          and metric_rows['landing_order_accuracy'][3] == 'fraction')
    check('the CSV carries precision and recall',
          metric_rows['breakdown_precision'][2] == '1.0'
          and metric_rows['breakdown_recall'][2] == '1.0')
    run_rows = {row[1]: row[2] for row in rows if row[0] == 'run'}
    check('the CSV carries provenance',
          run_rows['seed'] == '0' and run_rows['model'] == 'physics'
          and run_rows['dataset_hash'] == 'deadbeefcafe')
    check('the CSV counts match the report',
          {row[1]: row[2] for row in rows if row[0] == 'count'}
          == {'landings': '1', 'alerts': '1', 'aircraft': '2'})

    no_metrics = report_csv_text(report(with_metrics=False))
    check('a run without metrics is labelled, not zeroed',
          'none stored (no observed landing order)' in no_metrics
          and 'landing_order_accuracy' not in no_metrics)

    figure = build_report_figure(report())
    axes = figure.axes[0]
    heights = [patch.get_height() for patch in axes.patches]
    check('the PNG figure plots the stored fractions',
          heights == [0.769, 1.0, 1.0], f'-> {heights}')
    check('the PNG title names the run and model',
          '#7' in axes.get_title() and 'physics' in axes.get_title(),
          axes.get_title())

    empty_figure = build_report_figure(report(with_metrics=False))
    empty_axes = empty_figure.axes[0]
    check('a run without metrics gets a labelled empty chart',
          len(empty_axes.patches) == 0
          and any('No accuracy metrics' in text.get_text()
                  for text in empty_axes.texts))

    with tempfile.TemporaryDirectory() as folder:
        folder = Path(folder)
        csv_path = write_report_csv(report(), folder / 'run7.csv')
        png_path = write_report_png(report(), folder / 'run7.png')
        check('the CSV is written', csv_path.exists()
              and 'landing_order_accuracy' in csv_path.read_text('utf-8'))
        check('the PNG is written', png_path.exists()
              and png_path.stat().st_size > 5000,
              f'-> {png_path.stat().st_size if png_path.exists() else 0} bytes')
        import matplotlib.image as mpimg
        image = mpimg.imread(png_path)
        check('the PNG has real chart dimensions',
              image.shape[0] > 300 and image.shape[1] > 500,
              f'-> {image.shape}')

    return checker.finish()


if __name__ == '__main__':
    sys.exit(main())
