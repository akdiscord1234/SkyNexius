"""Statistics queries: every number the Historical Statistics tab shows.

The statistics tab imports this module and :class:`Database` only - never the
engine, never a source. Each function reads stored rows and returns an empty
structure when nothing has been saved, so the UI can show "No data yet - run
Model Testing" instead of a zero. Nothing here recomputes a metric: a value
shown by the statistics tab is a value `evaluate_run` produced at save time.
"""

from __future__ import annotations

import json
from datetime import datetime

from .db import Database

#: Exact text every empty panel shows. One string, one place.
EMPTY_MESSAGE = 'No data yet - run Model Testing'

#: Metric groups the tab renders, in panel order.
#:
#: ``landing_order_accuracy`` asks for the *complete* eventual landing order to
#: be predicted exactly. A live or simulated stream lands aircraft over time, so
#: at any instant only part of the eventual order is airborne and the metric is
#: structurally near zero even when every relative order is right.
#: ``landing_order_accuracy_common`` asks only that the aircraft the station has
#: an opinion about are in the right relative order, which is the operationally
#: meaningful question. Both are charted so neither is hidden.
ORDER_METRICS = ('landing_order_accuracy', 'landing_order_accuracy_common',
                 'kendall_tau')
QUALITY_METRICS = ('breakdown_precision', 'breakdown_recall')
TIMING_METRICS = ('warning_lead_time_s', 'false_alerts_per_hour')
ALL_METRICS = ORDER_METRICS + QUALITY_METRICS + TIMING_METRICS

#: Periods accepted by the arrivals/departures panels.
PERIODS = ('day', 'week', 'month', 'all')


def _period_key(created_utc: str, period: str) -> str:
    """Group key for a stored run timestamp."""
    if period == 'all':
        return 'all time'
    try:
        stamp = datetime.fromisoformat(created_utc)
    except (TypeError, ValueError):
        return 'unknown'
    if period == 'day':
        return stamp.strftime('%Y-%m-%d')
    if period == 'week':
        iso = stamp.isocalendar()
        return f'{iso.year}-W{iso.week:02d}'
    if period == 'month':
        return stamp.strftime('%Y-%m')
    raise ValueError(f'unknown period {period!r}; expected one of {PERIODS}')


def has_metrics(db: Database) -> bool:
    """True when at least one saved run carries a scored metric."""
    row = db.connection.execute('SELECT 1 FROM metrics LIMIT 1').fetchone()
    return row is not None


def metric_by_model(db: Database, metric: str) -> dict[str, dict]:
    """Mean of one stored metric per model, with the number of runs behind it.

    Returns ``{}`` when no run stored that metric - the caller shows the empty
    message rather than a zero.
    """
    rows = db.connection.execute(
        'SELECT model, AVG(value) AS mean, COUNT(*) AS n, MIN(value) AS low,'
        ' MAX(value) AS high FROM metrics WHERE metric = ?'
        ' GROUP BY model ORDER BY model', (metric,)).fetchall()
    return {row['model']: {'mean': round(float(row['mean']), 3),
                           'n': int(row['n']),
                           'low': round(float(row['low']), 3),
                           'high': round(float(row['high']), 3)}
            for row in rows}


def comparison(db: Database, metrics=ALL_METRICS) -> dict[str, dict]:
    """Per-model comparison across the requested metrics.

    ``{model: {metric: {mean, n, low, high}}}``; a model that never stored a
    metric simply has no entry for it.
    """
    table: dict[str, dict] = {}
    for metric in metrics:
        for model, summary in metric_by_model(db, metric).items():
            table.setdefault(model, {})[metric] = summary
    return table


def comparison_rows(db: Database, metrics=ALL_METRICS) -> list[dict]:
    """Flattened comparison for a table: one row per model."""
    rows: list[dict] = []
    for model, per_metric in comparison(db, metrics).items():
        row = {'model': model,
               'runs': max((entry['n'] for entry in per_metric.values()),
                           default=0)}
        for metric in metrics:
            summary = per_metric.get(metric)
            row[metric] = summary['mean'] if summary else None
            row[f'{metric}_n'] = summary['n'] if summary else 0
        rows.append(row)
    return sorted(rows, key=lambda item: item['model'])


def order_accuracy(db: Database) -> dict[str, dict]:
    """Order accuracy and Kendall tau per model."""
    return comparison(db, ORDER_METRICS)


def breakdown_quality(db: Database) -> dict[str, dict]:
    """Breakdown precision and recall per model."""
    return comparison(db, QUALITY_METRICS)


def timing(db: Database) -> dict[str, dict]:
    """Warning lead time and false alerts per hour, per model."""
    return comparison(db, TIMING_METRICS)


def _runs_with_counts(db: Database) -> list[dict]:
    rows = db.connection.execute(
        'SELECT r.id, r.created_utc, r.model,'
        ' (SELECT COUNT(*) FROM landings l WHERE l.run_id = r.id) AS arrivals'
        ' FROM runs r ORDER BY r.id').fetchall()
    return [dict(row) for row in rows]


def arrivals_by_period(db: Database, period: str = 'day') -> list[dict]:
    """Landings recorded in saved runs, grouped by the run's creation date."""
    buckets: dict[str, dict] = {}
    for row in _runs_with_counts(db):
        key = _period_key(row['created_utc'], period)
        bucket = buckets.setdefault(key, {'period': key, 'arrivals': 0,
                                          'runs': 0})
        bucket['arrivals'] += int(row['arrivals'] or 0)
        bucket['runs'] += 1
    return [buckets[key] for key in sorted(buckets)]


def _departure_callsigns(db: Database, run_id: int) -> set[str]:
    """Callsigns ever classified as DEPARTURE in one run's stored frames.

    Stored frames are downsampled, so a departure shorter than the frame
    interval can be missed; the count is therefore "observed in stored frames".
    """
    names: set[str] = set()
    rows = db.connection.execute(
        'SELECT payload FROM frames WHERE run_id = ?', (int(run_id),)).fetchall()
    for row in rows:
        payload = json.loads(row['payload'])
        for track in payload.get('tracks', ()):
            if track.get('leg') == 'DEPARTURE':
                callsign = track.get('callsign') or ''
                if callsign:
                    names.add(callsign)
    return names


def departures_by_period(db: Database, period: str = 'day') -> list[dict]:
    """Departures seen in stored frames, grouped by the run's creation date."""
    buckets: dict[str, dict] = {}
    for row in _runs_with_counts(db):
        key = _period_key(row['created_utc'], period)
        bucket = buckets.setdefault(key, {'period': key, 'departures': 0,
                                          'runs': 0})
        bucket['departures'] += len(_departure_callsigns(db, row['id']))
        bucket['runs'] += 1
    return [buckets[key] for key in sorted(buckets)]


def aircraft_table(db: Database, run_id: int | None = None,
                   limit: int = 200) -> list[dict]:
    """Per-aircraft rows, aggregated over every run unless one run is given."""
    where = ' WHERE run_id = ?' if run_id is not None else ''
    params: list = [int(run_id)] if run_id is not None else []
    rows = db.connection.execute(
        'SELECT callsign, COUNT(DISTINCT run_id) AS runs,'
        ' SUM(landings) AS landings, MIN(min_rank) AS best_rank,'
        ' MAX(max_rank) AS worst_rank FROM aircraft' + where +
        ' GROUP BY callsign ORDER BY landings DESC, callsign LIMIT ?',
        params + [int(limit)]).fetchall()
    return [dict(row) for row in rows]


def adoption_levels(db: Database) -> list[dict]:
    """Stored adoption-simulation results from the newest adoption run.

    Adoption runs are written by the offline simulation with
    ``run_kind='adoption'`` in their notes; this function only reads them. It
    returns ``[]`` when no adoption run exists, so the panel shows the empty
    message rather than a fabricated curve.
    """
    rows = db.connection.execute(
        "SELECT notes_json FROM runs WHERE notes_json LIKE '%adoption%'"
        " ORDER BY id DESC").fetchall()
    for row in rows:
        try:
            notes = json.loads(row['notes_json'] or '{}')
        except (TypeError, ValueError):
            continue
        if notes.get('run_kind') != 'adoption':
            continue
        levels = notes.get('levels') or []
        if levels:
            return [dict(level) for level in levels]
    return []


def summary(db: Database) -> dict:
    """Counts the tab header shows; all zero when the database is empty.

    ``runs_with_metrics`` counts only runs that carry a *scored* metric. A run
    saved without observed truth stores ``frames_total`` and ``landings`` but
    no accuracy, so counting every run that has any metric row would claim the
    run was scored when it was not.
    """
    runs = db.connection.execute('SELECT COUNT(*) AS n FROM runs').fetchone()
    placeholders = ','.join('?' for _ in ALL_METRICS)
    scored = db.connection.execute(
        f'SELECT COUNT(DISTINCT run_id) AS n FROM metrics'
        f' WHERE metric IN ({placeholders})', ALL_METRICS).fetchone()
    hours = db.connection.execute(
        'SELECT COALESCE(SUM(hours), 0.0) AS total FROM runs').fetchone()
    landings = db.connection.execute(
        'SELECT COUNT(*) AS n FROM landings').fetchone()
    models = db.connection.execute(
        'SELECT DISTINCT model FROM runs ORDER BY model').fetchall()
    return {'runs': int(runs['n']), 'runs_with_metrics': int(scored['n']),
            'hours': round(float(hours['total']), 2),
            'landings': int(landings['n']),
            'models': [row['model'] for row in models]}
