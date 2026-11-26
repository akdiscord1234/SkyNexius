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
    ('assigned_s', 'assigned [s]'), ('holding_s', 'holding [s]'),
    ('fuel_holding_kg', 'hold fuel [kg]'), ('sequence_changes', 'seq changes'),
    ('violations', 'violations'), ('uncleared', 'uncleared'),
    ('go_arounds', 'go-arounds'), ('promotions', 'promotions'),
    ('processing_ms', 'seq time [ms]'),
)


def _layer(name: str, attribute: str):
    plugin = Plugin.loaded_plugins.get(name)
    return getattr(plugin.imp, attribute, None) if plugin else None


def run_algorithm(algorithm: str, source: str, scenario: Path,
                  trace: str, minutes: float) -> dict:
    """Run one algorithm for ``minutes`` and return its metrics."""
    cfg.SEQUENCING_ALGORITHM = algorithm
    bs.sim.reset()                                 # clears traffic and metrics

    if source == 'adsb':
        adsb = _layer('SKYNEXIUS_ADSB', 'adsb_layer')
        if adsb is None:
            raise SystemExit('ADS-B plugin is not loaded')
        adsb.start_replay(trace) if trace else adsb.start_live()
    else:
        bs.stack.stack(f'IC {scenario}')

    sequencing = _layer('SKYNEXIUS_SEQUENCING', 'sequencing_layer')
    steps = int(minutes * 60 * STEPS_PER_SECOND)
    for _ in range(steps):
        bs.sim.step()

    metrics = sequencing.seq.metrics(sequencing.fuel_total,
                                     sequencing.fuel_holding)
    metrics['aircraft_created'] = sequencing.landings
    return metrics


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
    parser.add_argument('--algorithm', default='both',
                        choices=('FCFS', 'RULES', 'both'))
    parser.add_argument('--source', default='sim', choices=('sim', 'adsb'))
    parser.add_argument('--trace', default='')
    parser.add_argument('--airport', default='')
    parser.add_argument('--minutes', type=float, default=20.0)
    args = parser.parse_args()

    bs.init(mode='sim', detached=True, workdir=str(VERSION_ROOT))
    if args.airport:
        bs.settings.airport = args.airport.upper()
    airport = cfg.airport()
    scenario = build_scenario(airport=airport)
    trace = args.trace or str(bs.settings.adsb_trace or '')

    print(f'airport {airport} ({cfg.airport_info(airport)["name"]}), '
          f'runway {cfg.default_runway(airport)}, source {args.source}, '
          f'{args.minutes:g} min per algorithm')
    if args.source == 'sim':
        print('scenario:', scenario.name)
    else:
        print('trace   :', trace or '(live OpenSky feed)')

    algorithms = ('FCFS', 'RULES') if args.algorithm == 'both' else (args.algorithm,)
    results = [(name, run_algorithm(name, args.source, scenario, trace,
                                    args.minutes))
               for name in algorithms]
    print_table(results)

    for name, metrics in results:
        if metrics.get('rule_firings'):
            print(f'\n{name} rule firings: {metrics["rule_firings"]}')

    if len(results) == 2:
        fcfs, rules = results[0][1], results[1][1]
        print('\ndifference (RULES - FCFS):')
        for key in ('avg_delay_s', 'p95_delay_s', 'holding_s',
                    'fuel_holding_kg', 'sequence_changes', 'violations'):
            left, right = fcfs.get(key), rules.get(key)
            if isinstance(left, (int, float)) and isinstance(right, (int, float)):
                print(f'  {key:<18} {right - left:+.2f}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
