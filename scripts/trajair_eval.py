"""Evaluate SkyNexius against a TrajAir (or ADS-B) trajectory file.

The TrajAir dataset is a trajectory dataset, not a set of landing-order
decisions: the landing order is derived from the trajectories, and the five
metrics are computed against the SkyNexius predictor (ETA = distance / speed).

    python scripts/trajair_eval.py --file data/trajair/trajair_day.csv
    python scripts/trajair_eval.py --file data/adsb/n57_trace.csv --by-point

No dataset is bundled with the repository: download TrajAir from the link in
the paper (Patrizi et al., *Predicting Like A Pilot*, 2022) and point --file at
one of its CSV files. The project's own ADS-B traces also work, which is handy
for a smoke test.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

VERSION_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(VERSION_ROOT.parent))

from scripts.skynnexius import config as cfg          # noqa: E402
from scripts.skynnexius import trajair               # noqa: E402

METRICS = (
    ('landing_order_accuracy', 'landing-order accuracy'),
    ('kendall_tau', "Kendall's tau"),
    ('warning_lead_time_s', 'warning lead time [s]'),
    ('swap_precision', 'order-swap precision'),
    ('swap_recall', 'order-swap recall'),
    ('false_alerts_per_hour', 'false alerts per hour'),
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--file', required=True,
                        help='trajectory CSV (TrajAir or an ADS-B trace)')
    parser.add_argument('--airport', default=None, help='airport code')
    parser.add_argument('--runway', default=None, help='runway designator')
    parser.add_argument('--sample-s', type=float, default=30.0,
                        help='seconds between predictions (default 30)')
    parser.add_argument('--by-point', action='store_true',
                        help='evaluate the file as one group instead of by day')
    args = parser.parse_args(argv)

    path = Path(args.file)
    if not path.is_absolute():
        candidate = VERSION_ROOT / path
        path = candidate if candidate.exists() else path
    if not path.exists():
        print(f'no such trajectory file: {path}')
        return 2

    summary = trajair.evaluate_dataset(
        path, airport=args.airport, runway=args.runway,
        by_day=not args.by_point, sample_s=args.sample_s)

    print(f'file      {summary["file"]}')
    print(f'airport   {summary["airport"]}  runway {summary["runway"]}')
    print(f'groups    {summary["days"]} '
          f'({summary["evaluated_days"]} with a landing order)')
    print(f'split     {"by day" if summary["split_by_day"] else "by point"}')
    print()
    for key, label in METRICS:
        value = summary.get(key)
        shown = '-' if value is None else (
            f'{value:.3f}' if isinstance(value, float) else str(value))
        print(f'{label:<28} {shown}')
    print()
    for day, result in summary['per_day'].items():
        if result.get('landing_order_accuracy') is None:
            continue
        order = ' -> '.join(result['observed_order'])
        print(f'day {day}: accuracy {result["landing_order_accuracy"]:.3f} '
              f'tau {result["kendall_tau"]:.3f}  {order}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
