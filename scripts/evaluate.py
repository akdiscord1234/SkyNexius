"""Evaluate the arrival-sequencing algorithms headlessly.

Runs the same traffic through FCFS and through the rule-based algorithm and
prints the metrics that the experiment needs, so the two can be compared:

    python scripts/evaluate.py                     # generated scenario, N57
    python scripts/evaluate.py --source adsb       # real ADS-B trace
    python scripts/evaluate.py --minutes 20 --algorithm RULES

The simulation is initialised once; each algorithm run does a full reset and
reloads its traffic, so both see exactly the same demand.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

VERSION_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(VERSION_ROOT.parent))

import bluesky as bs                              # noqa: E402
from bluesky.core.plugin import Plugin            # noqa: E402

from scripts.scenario_builder import build_scenario   # noqa: E402
from scripts.skynnexius import config as cfg          # noqa: E402

#: Simulation steps per second of simulated time (dt = 0.05 s).
STEPS_PER_SECOND = 20

METRIC_FIELDS = (
    ('landed', 'landed'), ('avg_delay_s', 'avg delay [s]'),
    ('p95_delay_s', 'p95 delay [s]'), ('max_delay_s', 'max delay [s]'),
    ('avg_spacing_s', 'spacing [s]'), ('avg_extends', 'extends/landing'),
    ('go_arounds', 'go-arounds'), ('go_around_rate', 'GA per approach'),
    ('conflicts', 'conflicts'), ('advisories', 'advisories'),
    ('holding_s', 'holding [s]'), ('fuel_holding_kg', 'hold fuel [kg]'),
    ('radio_calls', 'radio calls'), ('radio_lost', 'calls lost'),
    ('violations', 'violations'), ('uncleared', 'uncleared'),
    ('processing_ms', 'seq time [ms]'),
)

#: The three conditions of the experiment.
#: label, algorithm, advisories
CONDITIONS = {
    'A': ('A pilots (limited info)', 'RULES', False),
    'B': ('B pilots + SkyNexius', 'RULES', True),
    'C': ('C idealised tower', 'FCFS', None),
}

#: Calibration bands for the pilot model [low, high, description].
#: These are the values the model is being calibrated *to*; they are planning
#: assumptions from AC 90-66C / AIM practice and must be replaced by measured
#: values from real pattern data (TrajAir / KBTP) before they are quoted.
CALIBRATION_TARGETS = (
    ('avg_extends', 0.2, 2.0, 'downwind extensions per landing'),
    ('avg_spacing_s', 30.0, 90.0, 'spacing at the threshold [s]'),
    ('go_around_rate', 0.0, 0.15, 'go-arounds per approach'),
)


def _layer(name: str, attribute: str):
    plugin = Plugin.loaded_plugins.get(name)
    return getattr(plugin.imp, attribute, None) if plugin else None


def run_algorithm(algorithm: str, source: str, airport: str,
                  trace: str, minutes: float,
                  seed: int | None = None,
                  advisor: bool | None = None) -> dict:
    """Run one algorithm for ``minutes`` and return its metrics."""
    cfg.SEQUENCING_ALGORITHM = algorithm
    cfg.ADVISOR_ENABLED = bool(advisor)
    bs.sim.reset()                                 # clears traffic and metrics

    if source == 'adsb':
        adsb = _layer('SKYNEXIUS_ADSB', 'adsb_layer')
        if adsb is None:
            raise SystemExit('ADS-B plugin is not loaded')
        adsb.start_replay(trace) if trace else adsb.start_live()
    else:
        # The traffic matches the model: straight-in for the central sequencer,
        # a VFR pattern for the pilots.
        scenario = build_scenario(airport=airport, algorithm=algorithm,
                                  seed=seed)
        bs.stack.stack(f'IC {scenario}')

    sequencing = _layer('SKYNEXIUS_SEQUENCING', 'sequencing_layer')
    if advisor is not None and hasattr(sequencing.seq, 'set_advisor'):
        sequencing.seq.set_advisor(advisor)

    steps = int(minutes * 60 * STEPS_PER_SECOND)
    for _ in range(steps):
        bs.sim.step()

    return sequencing.seq.metrics(sequencing.fuel_total,
                                  sequencing.fuel_holding)


def aggregate(runs: list[dict]) -> dict:
    """Mean and spread of a set of runs (same scenario family, many seeds)."""
    if not runs:
        return {}
    keys = set().union(*runs)
    summary = {}
    for key in keys:
        values = [run[key] for run in runs if isinstance(run.get(key),
                                                         (int, float))]
        if not values:
            summary[key] = runs[0].get(key)
            continue
        mean = sum(values) / len(values)
        variance = sum((value - mean) ** 2 for value in values) / len(values)
        summary[key] = round(mean, 2)
        summary[f'{key}_sd'] = round(variance ** 0.5, 2)
    return summary



def print_table(results: list[tuple[str, dict]]) -> None:
    """Print the comparison table."""
    header = f'{"metric":<16}' + ''.join(f'{name:>12}' for name, _ in results)
    print('\n' + header)
    print('-' * len(header))
    for key, label in METRIC_FIELDS:
        row = f'{label:<16}'
        for _, metrics in results:
            value = metrics.get(key)
            row += f'{value:>12.2f}' if isinstance(value, float) else \
                   f'{str(value) if value is not None else "-":>12}'
        print(row)


def main() -> int:
    parser = argparse.ArgumentParser(description='SkyNexius sequencing evaluation')
    parser.add_argument('--conditions', default='AB',
                        help='conditions to run: A pilots, B pilots+advisory, C tower')
    parser.add_argument('--source', default='sim', choices=('sim', 'adsb'))
    parser.add_argument('--trace', default='')
    parser.add_argument('--airport', default='')
    parser.add_argument('--minutes', type=float, default=20.0)
    parser.add_argument('--seeds', type=int, default=1,
                        help='number of randomised traffic samples to average')
    args = parser.parse_args()

    bs.init(mode='sim', detached=True, workdir=str(VERSION_ROOT))
    if args.airport:
        bs.settings.airport = args.airport.upper()
    airport = cfg.airport()
    trace = args.trace or str(bs.settings.adsb_trace or '')
    letters = [letter.strip().upper() for letter in args.conditions.split(',')
               if letter.strip()]
    seeds = list(range(args.seeds)) if args.seeds > 1 else [None]

    print(f'airport {airport} ({cfg.airport_info(airport)["name"]}), '
          f'runway {cfg.default_runway(airport)}, source {args.source}, '
          f'{args.minutes:g} min per run, {args.seeds} sample(s), '
          f'conditions {",".join(letters)}')

    results = []
    for letter in letters:
        label, algorithm, advisories = CONDITIONS[letter]
        runs = [run_algorithm(algorithm, args.source, airport, trace,
                              args.minutes, seed, advisories)
                for seed in seeds]
        results.append((label, aggregate(runs) if len(runs) > 1 else runs[0]))
    print_table(results)

    # Calibration of the pilot model against the target bands
    pilot = [metrics for label, metrics in results
             if label.startswith('A') and metrics]
    if pilot:
        print('\ncalibration of the pilot model (target band in brackets):')
        for key, low, high, description in CALIBRATION_TARGETS:
            value = pilot[0].get(key)
            if value is None:
                continue
            inside = low <= value <= high
            print(f'  {description:<38} {value:9.2f}  [{low:g}, {high:g}]  '
                  f'{"ok" if inside else "OUTSIDE"}')

    if len(results) >= 2:
        baseline = results[0][1]
        print('\ndifference against condition A:')
        for label, metrics in results[1:]:
            print(f'  {label}:')
            for key in ('conflicts', 'go_arounds', 'go_around_rate',
                        'avg_spacing_s', 'avg_delay_s'):
                left, right = baseline.get(key), metrics.get(key)
                if isinstance(left, (int, float)) and isinstance(right, (int, float)):
                    print(f'    {key:<18} {right - left:+.2f}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
