"""Headless runner: phase 1 has no UI, so this is how a run is inspected.

    python -m skynexius.cli replay --file data/traces/n57_trace.csv
    python -m skynexius.cli sim --minutes 10 --seed 0
    python -m skynexius.cli replay --file ... --json

A run is the same code path the UI will use: a source, the engine, one update
per simulated second, then :func:`skynexius.engine.metrics.evaluate_run` for
scoring. Nothing here prints a number that was not produced by the run.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

from .engine import Engine
from .engine import config as cfg
from .engine.metrics import RunRecord, TruthView, evaluate_run
from .engine.types import Snapshot
from .sources.sensor import SensorSettings
from .sources.sim_source import SimSource
from .sources.trajair import TrajAirReplay, truth_from_samples
from .storage import DEFAULT_DB, Database


def run_source(source, engine: Engine, step_s: float = 1.0,
               max_duration_s: float | None = None,
               on_frame=None) -> list[Snapshot]:
    """Drive a source through the engine, one simulated second at a time."""
    source.start()
    frames: list[Snapshot] = []
    t_s = 0.0
    end_s = source.meta.end_s if max_duration_s is None else max_duration_s
    while True:
        observations = source.observations(t_s)
        snapshot = engine.update(t_s, observations)
        frames.append(snapshot)
        if on_frame is not None:
            on_frame(snapshot)
        if source.finished or (end_s is not None and t_s >= end_s):
            break
        t_s += step_s
    source.stop()
    return frames


def _report(result: dict, frames: list[Snapshot]) -> None:
    """Print the result of a run (only values the run produced)."""
    status = result.get('status')
    if status != 'ok':
        print(f'status            {status} '
              f'(no observed landing order to compare against)')
        print(f'updates           {len(frames)}')
        return
    order = ' -> '.join(result['observed_order'])
    print(f'observed order    {order}')
    print(f'aircraft          {result["aircraft"]}')
    print(f'evaluated updates {result["frames"]} over {result["hours"]:.2f} h')
    print(f'order accuracy    {result["landing_order_accuracy"]:.3f} '
          f'(complete eventual order)')
    print(f'order accuracy    {result["landing_order_accuracy_common"]:.3f} '
          f'(known aircraft - the meaningful one for a live stream)')
    print(f"Kendall's tau     {result['kendall_tau']}")
    print(f'breakdown P/R     {result["breakdown_precision"]} / '
          f'{result["breakdown_recall"]}')
    print(f'warning lead      {result["warning_lead_time_s"]} s')
    print(f'false alerts      {result["false_alerts_per_hour"]} / h')
    print(f'order flips       {result["order_flips_per_minute"]} / min')
    print(f'seed              {result["seed"]}')


def _git_commit() -> str:
    """Short commit of the checked-out tree, or '' outside a repository."""
    try:
        return subprocess.check_output(
            ['git', 'rev-parse', '--short', 'HEAD'],
            cwd=str(Path(__file__).resolve().parents[1]),
            text=True, stderr=subprocess.DEVNULL).strip()
    except (OSError, subprocess.SubprocessError):
        return ''


def _print_run_list(rows: list[dict]) -> None:
    """List saved runs; empty means the UI must say 'No data yet'."""
    if not rows:
        print('No data yet - run Model Testing')
        return
    print(f'{"id":>4}  {"created":<19} {"source":<18} {"seed":>4} '
          f'{"model":<8} {"status":<9} {"frames":>6}')
    for row in rows:
        print(f'{row["id"]:>4}  {row["created_utc"][:19]:<19} '
              f'{row["source_name"][:18]:<18} {row["seed"]:>4} '
              f'{row["model"]:<8} {row["status"]:<9} {row["frames"]:>6}')


def _print_report(report: dict) -> None:
    """Print a saved run: only values that were stored."""
    run = report['run']
    print(f'run #{run["id"]}  {run["created_utc"]}')
    print(f'source        {run["source_name"]} ({run["source_kind"]})')
    print(f'seed          {run["seed"]}   model {run["model"]}')
    print(f'engine        {run["engine_version"]}  '
          f'commit {run["git_commit"] or "-"}')
    print(f'settings hash {run["settings_hash"]}  '
          f'dataset {run["dataset_hash"] or "-"}')
    print(f'status        {run["status"]}  frames {run["frames"]}  '
          f'hours {run["hours"]}')
    if not report['metrics']:
        print('metrics       none stored (no observed landing order)')
    for row in report['metrics']:
        unit = f' {row["unit"]}' if row['unit'] else ''
        print(f'  {row["metric"]:<32} {row["value"]:>10.3f}{unit}')
    print(f'landings      {len(report["landings"])}')
    print(f'alerts        {len(report["alerts"])}')
    print(f'aircraft      {len(report["aircraft"])}')


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='SkyNexius headless runner')
    sub = parser.add_subparsers(dest='mode', required=True)

    replay = sub.add_parser('replay', help='replay a trajectory CSV')
    replay.add_argument('--file', required=True)
    replay.add_argument('--seed', type=int, default=0)
    replay.add_argument('--step', type=float, default=1.0)
    replay.add_argument('--start-s', type=float, default=None,
                        help='clip the replay to this offset from the first row')
    replay.add_argument('--duration-s', type=float, default=None,
                        help='clip the replay to this many seconds')

    sim = sub.add_parser('sim', help='run the pattern simulation')
    sim.add_argument('--minutes', type=float, default=10.0)
    sim.add_argument('--seed', type=int, default=0)
    sim.add_argument('--headway', type=float, default=150.0)
    sim.add_argument('--step', type=float, default=1.0)
    sim.add_argument('--adsb-fraction', type=float, default=0.5)

    for sub_parser in (replay, sim):
        sub_parser.add_argument('--airport', default=cfg.DEFAULT_AIRPORT)
        sub_parser.add_argument('--json', action='store_true')
        sub_parser.add_argument('--save', action='store_true',
                                help='store the finished run in SQLite')
        sub_parser.add_argument('--db', default=str(DEFAULT_DB))

    runs_cmd = sub.add_parser('runs', help='list saved runs')
    runs_cmd.add_argument('--db', default=str(DEFAULT_DB))
    runs_cmd.add_argument('--limit', type=int, default=20)

    report_cmd = sub.add_parser('report', help='print one saved run')
    report_cmd.add_argument('--run', type=int, required=True)
    report_cmd.add_argument('--db', default=str(DEFAULT_DB))

    train_cmd = sub.add_parser('train-ml', help='train the GBM from saved runs')
    train_cmd.add_argument('--db', default=str(DEFAULT_DB))
    train_cmd.add_argument(
        '--out', default=str(Path('data') / 'models' / 'default.joblib'))
    train_cmd.add_argument('--seed', type=int, default=0)
    train_cmd.add_argument('--holdout', type=float, default=0.3)

    adopt_cmd = sub.add_parser(
        'adopt', help='simulate conflicts vs. advisory adoption')
    adopt_cmd.add_argument('--seed', type=int, default=0)
    adopt_cmd.add_argument('--arrivals', type=int, default=120)
    adopt_cmd.add_argument('--db', default=str(DEFAULT_DB))
    adopt_cmd.add_argument('--save', action='store_true',
                           help='store the adoption run in SQLite')

    args = parser.parse_args(argv)
    if args.mode == 'adopt':
        from .adoption import run_adoption, save_adoption
        results = run_adoption(seed=args.seed, arrivals=args.arrivals)
        print(json.dumps({'label': 'simulation results', 'levels': results},
                         indent=2))
        if args.save:
            with Database(args.db) as database:
                run_id = save_adoption(database, results, seed=args.seed,
                                       git_commit=_git_commit())
            print(f'saved adoption run #{run_id}')
        return 0
    if args.mode == 'train-ml':
        from .train import InsufficientTrainingData, train_model
        try:
            provenance = train_model(args.db, args.out, seed=args.seed,
                                     holdout=args.holdout)
        except (InsufficientTrainingData, FileNotFoundError) as error:
            print(f'cannot train: {error}', file=sys.stderr)
            return 2
        print(json.dumps(provenance, indent=2))
        print(f'saved model       {args.out}')
        return 0
    if args.mode in ('runs', 'report'):
        with Database(args.db) as database:
            if args.mode == 'runs':
                _print_run_list(database.runs(limit=args.limit))
                return 0
            report = database.report(args.run)
        if report is None:
            print(f'no saved run {args.run} in {args.db}', file=sys.stderr)
            return 2
        _print_report(report)
        return 0
    airport = cfg.get_airport(args.airport)
    settings = cfg.EngineSettings()
    engine = Engine(airport, settings, seed=args.seed)

    if args.mode == 'replay':
        path = Path(args.file)
        if not path.is_absolute():
            candidate = Path(__file__).resolve().parents[1] / path
            path = candidate if candidate.exists() else path
        if not path.exists():
            print(f'no such trajectory file: {path}', file=sys.stderr)
            return 2
        # Ground contacts are kept: a receiver does see aircraft on the
        # ground, and the engine needs them to infer a touchdown at all on
        # feeds whose altitude freezes when the aircraft lands.
        source = TrajAirReplay(path, settings=settings, airport=airport,
                               start_s=args.start_s,
                               duration_s=args.duration_s,
                               include_ground=True)
        source_kind = 'REPLAY'
    else:
        # Build the sensor before the source: SourceMeta records the ADS-B
        # fraction actually used, so provenance cannot disagree with the run.
        sensor_settings = SensorSettings(adsb_fraction=args.adsb_fraction)
        source = SimSource(airport=airport, settings=settings,
                           seed=args.seed, duration_s=args.minutes * 60.0,
                           headway_s=args.headway,
                           sensor_settings=sensor_settings)
        source_kind = 'SIM'

    frames = run_source(source, engine, step_s=args.step)

    # Truth is derived *after* the run and never enters the engine. For a
    # replay it is the landing times found in the trajectory; for the
    # simulation it is the sim's own landings, restricted to aircraft the
    # station could observe (ADS-B or radio), so silent unequipped traffic is
    # not graded.
    if source_kind == 'REPLAY':
        truth = truth_from_samples(source.samples, airport, settings)
    else:
        truth = TruthView(landings=source.truth_landings(),
                          source='simulation')
    dataset_path = str(source.path) if getattr(source, 'path', None) else ''
    record = RunRecord(frames=frames, truth=truth, settings=settings,
                       seed=args.seed, source_kind=source_kind,
                       source_name=source.meta.name,
                       dataset_path=dataset_path,
                       dataset_hash=source.meta.dataset_hash,
                       model=engine.primary_model)
    result = evaluate_run(record)
    result.update({'landings_inferred': len(engine.landings),
                   'counters': dict(engine.counters),
                   'airport': airport.code, 'runway': airport.runway,
                   'source': source.meta.name})
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(f'airport           {airport.code} runway {airport.runway} '
              f'(CTAF {airport.ctaf_mhz})')
        print(f'source            {source.meta.name}')
        _report(result, frames)
        print(f'landings inferred {result["landings_inferred"]}')
    if args.save:
        with Database(args.db) as database:
            run_id = database.save_run(record, git_commit=_git_commit(),
                                       notes={'argv': list(sys.argv[1:])})
        print(f'saved run         #{run_id} -> {args.db}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
