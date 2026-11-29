"""SQLite storage of finished runs.

Guarantees, all testable:

* one saved run carries its provenance: engine version, git commit, seed, the
  full settings JSON and its hash, the dataset path and content hash, the model
  and the source;
* the stored metrics are exactly the numbers `evaluate_run` produced - a metric
  that was not computed is absent, never zero;
* a run with no truth still saves its frames and counters, with
  `status='no_truth'` and no metric rows, so the UI can say "No data yet";
* reads return only stored values, so every chart and table can be traced back
  to a run.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

from .. import __version__
from ..engine.metrics import RunRecord, evaluate_run
from ..engine.types import SEVERITY_RANK, Snapshot
from .schema import DDL, SCHEMA_VERSION

#: Default database file (gitignored): data/skynexius.sqlite3.
DEFAULT_DB = Path(__file__).resolve().parents[2] / 'data' / 'skynexius.sqlite3'

#: Units of the stored metrics, for the report tables.
METRIC_UNITS = {
    'landing_order_accuracy': 'fraction',
    'landing_order_accuracy_common': 'fraction',
    'kendall_tau': 'tau',
    'breakdown_precision': 'fraction',
    'breakdown_recall': 'fraction',
    'warning_lead_time_s': 's',
    'false_alerts_per_hour': 'per_hour',
    'non_pair_alerts_per_hour': 'per_hour',
    'order_flips_per_minute': 'per_minute',
    'hours': 'h',
    'aircraft': 'count',
    'landings': 'count',
    'frames': 'count',
    'frames_total': 'count',
    'alerts': 'count',
}

#: Result keys that belong to the run row, not to the metric table.
PROVENANCE_KEYS = {'seed'}


def settings_digest(settings) -> str:
    """Short, stable hash of a settings object (for provenance)."""
    payload = json.dumps(asdict(settings), sort_keys=True, default=str)
    return hashlib.sha256(payload.encode('utf-8')).hexdigest()[:16]


class Database:
    """Thin SQLite wrapper: one writer per run, WAL, foreign keys on."""

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path is not None else DEFAULT_DB
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(str(self.path))
        self.connection.row_factory = sqlite3.Row
        self.connection.execute('PRAGMA foreign_keys = ON')
        self.connection.execute('PRAGMA journal_mode = WAL')
        self.connection.executescript(DDL)
        self.connection.execute(
            'INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)',
            ('schema_version', str(SCHEMA_VERSION)))
        self.connection.commit()

    # ------------------------------------------------------------------
    def close(self) -> None:
        self.connection.close()

    def __enter__(self) -> 'Database':
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()

    @property
    def schema_version(self) -> int:
        row = self.connection.execute(
            'SELECT value FROM meta WHERE key = ?', ('schema_version',)
        ).fetchone()
        return int(row['value']) if row else 0

    def has_data(self) -> bool:
        """False means the UI must show 'No data yet - run Model Testing'."""
        row = self.connection.execute('SELECT COUNT(*) AS n FROM runs'
                                      ).fetchone()
        return bool(row and row['n'])

    # ------------------------------------------------------------------
    def save_run(self, record: RunRecord, frame_interval_s: float = 2.0,
                 git_commit: str = '', notes: dict | None = None) -> int:
        """Store one finished run and return its id."""
        result = evaluate_run(record)
        settings_json = json.dumps(asdict(record.settings), sort_keys=True,
                                   default=str)
        times = [frame.t_s for frame in record.frames]
        # ``with connection`` commits on success and rolls back on any error,
        # so a failed save never leaves a partial run behind on a reused handle.
        with self.connection:
            cursor = self.connection.execute(
                'INSERT INTO runs (created_utc, engine_version, git_commit,'
                ' source_kind, source_name, dataset_path, dataset_hash, seed,'
                ' settings_json, settings_hash, model, status, frame_interval_s,'
                ' started_s, ended_s, frames, hours, notes_json)'
                ' VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                (datetime.now(timezone.utc).isoformat(timespec='seconds'),
                 __version__, git_commit, record.source_kind,
                 record.source_name, record.dataset_path, record.dataset_hash,
                 record.seed, settings_json,
                 settings_digest(record.settings), record.model,
                 result.get('status', 'ok'), float(frame_interval_s),
                 min(times) if times else None,
                 max(times) if times else None, len(record.frames),
                 result.get('hours'),
                 json.dumps(notes or {}, sort_keys=True, default=str)))
            run_id = int(cursor.lastrowid)
            self._save_metrics(run_id, record, result)
            self._save_frames(run_id, record.frames, frame_interval_s)
            self._save_aggregates(run_id, record.frames)
            self._save_truth(run_id, record)
        return run_id

    def _save_truth(self, run_id: int, record: RunRecord) -> None:
        """Store the observed landing times used for scoring (labels)."""
        if record.truth is None or not record.truth.landings:
            return
        self.connection.executemany(
            'INSERT OR REPLACE INTO truth_landings (run_id, callsign, t_s)'
            ' VALUES (?, ?, ?)',
            [(run_id, callsign, float(t_s))
             for callsign, t_s in sorted(record.truth.landings.items())])

    # ------------------------------------------------------------------
    def _save_metrics(self, run_id: int, record: RunRecord,
                      result: dict) -> None:
        """Store only numbers the scoring actually produced."""
        n = int(result.get('frames') or 0) or None
        rows = [(run_id, record.model, key, float(value),
                 METRIC_UNITS.get(key, ''), n)
                for key, value in result.items()
                if key not in PROVENANCE_KEYS
                and isinstance(value, (int, float))
                and not isinstance(value, bool)]
        self.connection.executemany(
            'INSERT OR REPLACE INTO metrics'
            ' (run_id, model, metric, value, unit, n) VALUES (?,?,?,?,?,?)',
            rows)

    def _save_frames(self, run_id: int, frames: list[Snapshot],
                     interval_s: float) -> None:
        """Store a downsampled snapshot stream plus the final frame."""
        rows: list[tuple] = []
        last_saved = None
        for frame in frames:
            if (last_saved is not None
                    and frame.t_s - last_saved < interval_s - 1e-9):
                continue
            rows.append((run_id, float(frame.t_s),
                         json.dumps(frame.to_dict(), sort_keys=True)))
            last_saved = frame.t_s
        if frames and (not rows or rows[-1][1] != frames[-1].t_s):
            rows.append((run_id, float(frames[-1].t_s),
                         json.dumps(frames[-1].to_dict(), sort_keys=True)))
        self.connection.executemany(
            'INSERT OR REPLACE INTO frames (run_id, t_s, payload)'
            ' VALUES (?, ?, ?)', rows)

    def _save_aggregates(self, run_id: int,
                         frames: list[Snapshot]) -> None:
        """Landings, alert summaries and per-aircraft rows from the frames."""
        landings: set[tuple[str, float]] = set()
        alerts: dict[str, dict] = {}
        aircraft: dict[str, dict] = {}

        def aircraft_row(callsign: str, t_s: float) -> dict:
            row = aircraft.get(callsign)
            if row is None:
                row = {'first': t_s, 'last': t_s,
                       'min_rank': None, 'max_rank': None}
                aircraft[callsign] = row
            row['first'] = min(row['first'], t_s)
            row['last'] = max(row['last'], t_s)
            return row

        for frame in frames:
            for callsign, t_s in frame.landings:
                landings.add((callsign, float(t_s)))
            for track in frame.tracks:
                aircraft_row(track.callsign, frame.t_s)
            for entry in frame.order:
                row = aircraft_row(entry.callsign, frame.t_s)
                row['min_rank'] = (entry.rank if row['min_rank'] is None
                                   else min(row['min_rank'], entry.rank))
                row['max_rank'] = (entry.rank if row['max_rank'] is None
                                   else max(row['max_rank'], entry.rank))
            for breakdown in frame.breakdowns:
                agg = alerts.get(breakdown.breakdown_id)
                if agg is None:
                    alerts[breakdown.breakdown_id] = {
                        'kind': breakdown.kind, 'severity': breakdown.severity,
                        'first': frame.t_s, 'last': frame.t_s,
                        'aircraft': ','.join(breakdown.aircraft),
                        'count': 1}
                else:
                    agg['last'] = max(agg['last'], frame.t_s)
                    agg['count'] += 1
                    if (SEVERITY_RANK[breakdown.severity]
                            > SEVERITY_RANK[agg['severity']]):
                        agg['severity'] = breakdown.severity

        landing_count: dict[str, int] = {}
        for callsign, _t_s in landings:
            landing_count[callsign] = landing_count.get(callsign, 0) + 1

        self.connection.executemany(
            'INSERT INTO landings (run_id, callsign, t_s) VALUES (?, ?, ?)',
            [(run_id, callsign, t_s)
             for callsign, t_s in sorted(landings, key=lambda item: item[1])])
        self.connection.executemany(
            'INSERT INTO aircraft (run_id, callsign, first_seen_s,'
            ' last_seen_s, landings, min_rank, max_rank)'
            ' VALUES (?, ?, ?, ?, ?, ?, ?)',
            [(run_id, callsign, row['first'], row['last'],
              landing_count.get(callsign, 0), row['min_rank'],
              row['max_rank']) for callsign, row in sorted(aircraft.items())])
        self.connection.executemany(
            'INSERT INTO alerts (run_id, breakdown_id, kind, severity,'
            ' first_t_s, last_t_s, aircraft, occurrences)'
            ' VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
            [(run_id, breakdown_id, agg['kind'], agg['severity'],
              agg['first'], agg['last'], agg['aircraft'], agg['count'])
             for breakdown_id, agg in sorted(alerts.items())])

    # ------------------------------------------------------------------
    # Reads: only stored values, never a recomputation
    # ------------------------------------------------------------------
    def runs(self, limit: int = 50) -> list[dict]:
        rows = self.connection.execute(
            'SELECT id, created_utc, engine_version, git_commit, source_kind,'
            ' source_name, seed, model, status, frames, hours, settings_hash,'
            ' settings_json, dataset_path, dataset_hash FROM runs'
            ' ORDER BY id DESC LIMIT ?', (int(limit),)).fetchall()
        return [dict(row) for row in rows]

    def run(self, run_id: int) -> dict | None:
        row = self.connection.execute(
            'SELECT * FROM runs WHERE id = ?', (int(run_id),)).fetchone()
        return dict(row) if row else None

    def latest_run_id(self) -> int | None:
        row = self.connection.execute(
            'SELECT MAX(id) AS newest FROM runs').fetchone()
        return int(row['newest']) if row and row['newest'] is not None else None

    def metric_rows(self, run_id: int,
                    model: str | None = None) -> list[dict]:
        query = ('SELECT model, metric, value, unit, n FROM metrics'
                 ' WHERE run_id = ?')
        params: list = [int(run_id)]
        if model is not None:
            query += ' AND model = ?'
            params.append(model)
        rows = self.connection.execute(
            query + ' ORDER BY model, metric', params).fetchall()
        return [dict(row) for row in rows]

    def metrics_for(self, run_id: int,
                    model: str | None = None) -> dict[str, float]:
        return {row['metric']: row['value']
                for row in self.metric_rows(run_id, model)}

    def frames(self, run_id: int) -> list[dict]:
        rows = self.connection.execute(
            'SELECT payload FROM frames WHERE run_id = ? ORDER BY t_s',
            (int(run_id),)).fetchall()
        return [json.loads(row['payload']) for row in rows]

    def landings(self, run_id: int) -> list[dict]:
        rows = self.connection.execute(
            'SELECT callsign, t_s FROM landings WHERE run_id = ?'
            ' ORDER BY t_s', (int(run_id),)).fetchall()
        return [dict(row) for row in rows]

    def truth_landings(self, run_id: int) -> dict[str, float]:
        """Observed landing times from the dataset (scoring/training truth)."""
        rows = self.connection.execute(
            'SELECT callsign, t_s FROM truth_landings WHERE run_id = ?'
            ' ORDER BY t_s', (int(run_id),)).fetchall()
        return {row['callsign']: row['t_s'] for row in rows}

    def alerts(self, run_id: int) -> list[dict]:
        rows = self.connection.execute(
            'SELECT breakdown_id, kind, severity, first_t_s, last_t_s,'
            ' aircraft, occurrences FROM alerts WHERE run_id = ?'
            ' ORDER BY first_t_s', (int(run_id),)).fetchall()
        return [dict(row) for row in rows]

    def aircraft(self, run_id: int) -> list[dict]:
        rows = self.connection.execute(
            'SELECT callsign, first_seen_s, last_seen_s, landings, min_rank,'
            ' max_rank FROM aircraft WHERE run_id = ?'
            ' ORDER BY min_rank IS NULL, min_rank, callsign',
            (int(run_id),)).fetchall()
        return [dict(row) for row in rows]

    def report(self, run_id: int) -> dict | None:
        """Everything the report tab may show for one saved run."""
        run = self.run(run_id)
        if run is None:
            return None
        return {'run': run, 'metrics': self.metric_rows(run_id),
                'landings': self.landings(run_id),
                'alerts': self.alerts(run_id),
                'aircraft': self.aircraft(run_id)}
