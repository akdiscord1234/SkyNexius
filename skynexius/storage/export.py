"""Export a stored report to CSV.

The CSV is generated from ``Database.report()`` rows only, so it matches the
report pane line for line: one row per stored metric, with the run provenance
repeated on each row. A missing metric is simply absent - never an empty value.
"""

from __future__ import annotations

import csv
import io

FIELDS = ('run_id', 'created_utc', 'source_name', 'source_kind', 'seed',
          'model', 'status', 'metric', 'value', 'unit', 'n')


def report_csv(report: dict) -> str:
    """One CSV row per stored metric of one saved run."""
    run = report['run']
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator='\n')
    writer.writerow(FIELDS)
    for row in report['metrics']:
        writer.writerow([
            run['id'], run['created_utc'], run['source_name'],
            run['source_kind'], run['seed'], run['model'], run['status'],
            row['metric'], f'{row["value"]:.6f}', row['unit'],
            '' if row['n'] is None else row['n']])
    return buffer.getvalue()
