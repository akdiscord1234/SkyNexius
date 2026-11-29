"""CSV and PNG export of a saved report.

Both exports are built from the dict returned by ``Database.report()`` and from
nothing else: a metric that was not stored cannot appear in either file, and a
run without accuracy metrics gets an explicit note instead of a zero.

Matplotlib is imported lazily and forced to the Agg backend, so an export never
needs a display and never touches Qt.
"""

from __future__ import annotations

import csv
import io
from pathlib import Path

#: Fractions plotted on the PNG (only those present are drawn).
FRACTION_METRICS = ('landing_order_accuracy', 'breakdown_precision',
                    'breakdown_recall')

#: Run fields copied into the CSV header section.
RUN_FIELDS = ('id', 'created_utc', 'engine_version', 'git_commit',
              'source_name', 'source_kind', 'dataset_path', 'dataset_hash',
              'seed', 'model', 'status', 'settings_hash', 'frames', 'hours')


def report_csv_text(report: dict) -> str:
    """The report as CSV: provenance, metrics with units, and counts."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator='\n')
    writer.writerow(['section', 'key', 'value', 'unit'])
    run = report['run']
    for field in RUN_FIELDS:
        writer.writerow(['run', field, run.get(field), ''])
    for row in report['metrics']:
        writer.writerow(['metric', row['metric'], row['value'],
                         row.get('unit', '')])
    writer.writerow(['count', 'landings', len(report['landings']), 'count'])
    writer.writerow(['count', 'alerts', len(report['alerts']), 'count'])
    writer.writerow(['count', 'aircraft', len(report['aircraft']), 'count'])
    if run.get('status') != 'ok':
        writer.writerow(['note', 'metrics',
                         'none stored (no observed landing order)', ''])
    return buffer.getvalue()


def write_report_csv(report: dict, path) -> Path:
    """Write the CSV and return the path that was written."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(report_csv_text(report), encoding='utf-8')
    return target


def build_report_figure(report: dict):
    """Figure with the stored fraction metrics, rendered without pyplot.

    Using ``Figure`` + the Agg canvas directly keeps the export independent of
    whatever backend the UI has already loaded (QtAgg in Phase 4).
    """
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    run = report['run']
    values = {row['metric']: row['value'] for row in report['metrics']}
    keys = [key for key in FRACTION_METRICS if key in values]
    figure = Figure(figsize=(7.0, 4.0))
    FigureCanvasAgg(figure)
    axes = figure.add_subplot(111)
    if keys:
        labels = [key.replace('_', ' ') for key in keys]
        heights = [values[key] for key in keys]
        bars = axes.bar(labels, heights, color='#38bdf8', width=0.55)
        axes.set_ylim(0.0, 1.05)
        axes.set_ylabel('fraction')
        for bar, height in zip(bars, heights):
            axes.text(bar.get_x() + bar.get_width() / 2.0, height + 0.02,
                      f'{height:.3f}', ha='center', va='bottom', fontsize=9)
    else:
        axes.text(0.5, 0.5, 'No accuracy metrics stored for this run',
                  ha='center', va='center', transform=axes.transAxes)
        axes.set_xticks([])
        axes.set_yticks([])
    axes.set_title(f"SkyNexius run #{run['id']} - {run['model']} - "
                   f"seed {run['seed']}")
    figure.text(0.01, 0.01,
                f"status {run['status']} | frames {run['frames']} | "
                f"engine {run['engine_version']}", fontsize=8)
    figure.tight_layout()
    return figure


def write_report_png(report: dict, path, dpi: int = 150) -> Path:
    """Write the figure as PNG and return the path that was written."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    figure = build_report_figure(report)
    figure.savefig(target, dpi=dpi)
    return target
