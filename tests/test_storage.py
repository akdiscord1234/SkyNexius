"""Storage checks: provenance, exact metrics, aggregates, empty database.

Run:  python tests/test_storage.py
"""

from __future__ import annotations

import sys
import tempfile
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from harness import Checker                                 # noqa: E402
from skynexius import __version__                            # noqa: E402
from skynexius.engine import config as cfg                   # noqa: E402
from skynexius.engine.airport import PatternGeometry         # noqa: E402
from skynexius.engine.metrics import RunRecord, TruthView    # noqa: E402
from skynexius.engine.types import (FINAL, WARNING, Breakdown,  # noqa: E402
                                    OrderEntry, Snapshot, Track)
from skynexius.storage import Database                       # noqa: E402
from skynexius.storage.db import settings_digest             # noqa: E402

GEOMETRY = PatternGeometry(cfg.get_airport(), cfg.EngineSettings())
LAT, LON = GEOMETRY.to_latlon((-GEOMETRY.u[0] * 0.5, -GEOMETRY.u[1] * 0.5))


def frame(t_s: float, order: list[str], alerts=(), landings=()) -> Snapshot:
    tracks = tuple(
        Track(name, name, False, LAT, LON, 600.0, 70.0,
              GEOMETRY.heading_deg, -400.0, 0.05, 0.0, t_s, leg=FINAL,
              leg_confidence=1.0, eta_s=100.0 + t_s, eta_sigma_s=6.0)
        for name in ('N1', 'N2'))
    entries = tuple(OrderEntry(index + 1, name, name, 100.0 + t_s, 6.0, 0.9)
                    for index, name in enumerate(order))
    return Snapshot(t_s=t_s, tracks=tracks, order=entries,
                    breakdowns=tuple(alerts), landings=tuple(landings))


def sample_record(seed: int = 3) -> RunRecord:
    alert = Breakdown('spacing|N2|N1', 'spacing', WARNING, ('N2', 'N1'),
                      0.0, gap_s=30.0, explanation='predicted gap 30 s')
    frames = []
    for t_s in range(6):
        # The order starts wrong and becomes the observed order at t=3.
        order = ['N2', 'N1'] if t_s < 3 else ['N1', 'N2']
        alerts = (alert,) if t_s < 3 else ()
        landings = (('N1', 9.5),) if t_s == 5 else ()
        frames.append(frame(float(t_s), order, alerts, landings))
    return RunRecord(frames=frames,
                     truth=TruthView({'N1': 10.0, 'N2': 20.0}),
                     seed=seed, source_kind='TEST', source_name='unit test',
                     dataset_path='data/traces/x.csv', dataset_hash='abc123def456',
                     model='physics')


def main() -> int:
    checker = Checker('STORAGE')
    check = checker.check
    settings = cfg.EngineSettings()

    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / 'runs.sqlite3'
        db = Database(path)
        check('the schema version is recorded', db.schema_version == 2,
              f'-> {db.schema_version}')
        check('an empty database reports no data', db.has_data() is False)
        check('an empty database has no runs', db.runs() == [])
        check('a missing run has no report', db.report(1) is None)

        record = sample_record()
        run_id = db.save_run(record, frame_interval_s=2.0,
                             git_commit='abc1234', notes={'argv': ['test']})
        check('saving returns a run id', run_id == 1, f'-> {run_id}')
        check('the database now has data', db.has_data() is True)

        run = db.run(run_id)
        check('provenance: engine version', run['engine_version'] == __version__)
        check('provenance: git commit', run['git_commit'] == 'abc1234')
        check('provenance: seed', run['seed'] == 3)
        check('provenance: dataset hash', run['dataset_hash'] == 'abc123def456')
        check('provenance: dataset path', run['dataset_path'] == 'data/traces/x.csv')
        check('provenance: settings hash is short and stable',
              run['settings_hash'] == settings_digest(settings)
              and len(run['settings_hash']) == 16)
        check('provenance: model and status',
              run['model'] == 'physics' and run['status'] == 'ok')
        check('the frame interval is stored', run['frame_interval_s'] == 2.0)
        check('the run keeps its 6 source frames', run['frames'] == 6)

        metrics = db.metrics_for(run_id)
        check('accuracy stored exactly as scored',
              metrics['landing_order_accuracy'] == 0.5,
              f'-> {metrics.get("landing_order_accuracy")}')
        check('breakdown recall stored exactly',
              metrics['breakdown_recall'] == 1.0)
        check('breakdown precision stored exactly',
              metrics['breakdown_precision'] == 1.0)
        check('warning lead time stored in seconds',
              metrics['warning_lead_time_s'] == 20.0,
              f'-> {metrics.get("warning_lead_time_s")}')
        check('a status string is never stored as a metric',
              'status' not in metrics)
        check('the seed stays provenance, not a metric',
              'seed' not in metrics)
        units = {row['metric']: row['unit'] for row in db.metric_rows(run_id)}
        check('the lead time carries its unit', units['warning_lead_time_s'] == 's')

        frames = db.frames(run_id)
        check('frames are downsampled to 2 s plus the last frame',
              [item['t_s'] for item in frames] == [0.0, 2.0, 4.0, 5.0],
              f'-> {[item["t_s"] for item in frames]}')
        check('saved frames carry the landing order',
              'order' in frames[0] and len(frames[0]['order']) == 2)
        check('a stored frame rebuilds losslessly',
              Snapshot.from_dict(frames[0]).to_dict() == frames[0])

        landings = db.landings(run_id)
        check('landings are aggregated', len(landings) == 1
              and landings[0]['callsign'] == 'N1')
        truth = db.truth_landings(run_id)
        check('observed landing times are stored separately',
              truth == {'N1': 10.0, 'N2': 20.0}, f'-> {truth}')

        alerts = db.alerts(run_id)
        check('alerts are aggregated with an occurrence count',
              len(alerts) == 1 and alerts[0]['occurrences'] == 3,
              f'-> {alerts}')
        check('the alert keeps its first/last time',
              alerts[0]['first_t_s'] == 0.0 and alerts[0]['last_t_s'] == 2.0)

        aircraft = db.aircraft(run_id)
        n1 = next(row for row in aircraft if row['callsign'] == 'N1')
        check('per-aircraft row has ranks and landings',
              n1['min_rank'] == 1 and n1['max_rank'] == 2
              and n1['landings'] == 1, f'-> {n1}')

        second = db.save_run(sample_record(seed=4), frame_interval_s=2.0)
        check('two runs are listed newest first',
              [row['id'] for row in db.runs()] == [second, run_id])
        check('the latest run id is the newest', db.latest_run_id() == second)
        report = db.report(run_id)
        check('the report carries every stored table',
              set(report) == {'run', 'metrics', 'landings', 'alerts',
                              'aircraft'})
        check('report metrics are stored rows with units',
              all({'metric', 'value', 'unit'} <= set(row)
                  for row in report['metrics']))
        db.close()

        reopened = Database(path)
        check('data survives a reopen',
              reopened.has_data()
              and reopened.metrics_for(run_id)['landing_order_accuracy'] == 0.5)
        reopened.close()

        # A12: a failed save must roll back even when the same connection is
        # reused for the next run (the worker pattern).
        atomic = Database(Path(folder) / 'atomic.sqlite3')
        original_frames = atomic._save_frames

        def _boom(*args, **kwargs):
            raise RuntimeError('injected failure')

        atomic._save_frames = _boom
        try:
            atomic.save_run(sample_record(seed=8))
        except RuntimeError:
            pass
        finally:
            atomic._save_frames = original_frames
        recovered = atomic.save_run(sample_record(seed=9),
                                    frame_interval_s=2.0)
        detail = [tuple(row) for row in atomic.connection.execute(
            'SELECT r.id, (SELECT COUNT(*) FROM frames WHERE run_id=r.id),'
            ' (SELECT COUNT(*) FROM metrics WHERE run_id=r.id) FROM runs r')]
        check('a failed save leaves exactly one complete run on reuse',
              len(detail) == 1 and detail[0][0] == recovered
              and detail[0][1] == 4 and detail[0][2] > 0,
              f'-> {detail}')
        atomic.close()

    check('the same settings give the same digest',
          settings_digest(cfg.EngineSettings()) == settings_digest(settings))
    check('a changed setting changes the digest',
          settings_digest(replace(settings, min_gap_s=45.0))
          != settings_digest(settings))
    return checker.finish()


if __name__ == '__main__':
    sys.exit(main())
