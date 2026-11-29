"""Scoring metrics: pair definitions, denominators, empty states.

Regression tests for audit finding F3: comparing *directed* pair sets halved
breakdown recall for a correctly alerted swap.

Run:  python tests/test_metrics.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from harness import Checker                                     # noqa: E402
from skynexius.engine.metrics import (RunRecord, TruthView,     # noqa: E402
                                      evaluate_run)
from skynexius.engine.order import changed_pairs, kendall_distance  # noqa: E402
from skynexius.engine.types import (Breakdown, OrderEntry,      # noqa: E402
                                    Snapshot)


def frame(t_s: float, order: list[str],
          alerts: tuple = ()) -> Snapshot:
    entries = tuple(OrderEntry(rank=index + 1, track_id=f'{name}#{index}',
                               callsign=name, eta_s=100.0 + index * 100.0,
                               eta_sigma_s=5.0, confidence=0.9)
                    for index, name in enumerate(order))
    return Snapshot(t_s=float(t_s), order=entries, breakdowns=tuple(alerts))


def main() -> int:
    checker = Checker('METRICS')
    check = checker.check

    check('one adjacent swap is one changed pair',
          changed_pairs(['B', 'A'], ['A', 'B']) == {('A', 'B')},
          f'-> {changed_pairs(["B", "A"], ["A", "B"])}')
    reversal = changed_pairs(['C', 'B', 'A'], ['A', 'B', 'C'])
    check('a full reversal is three changed pairs', len(reversal) == 3,
          f'-> {reversal}')
    check('an unchanged order has no changed pairs',
          changed_pairs(['A', 'B'], ['A', 'B']) == set())
    check('kendall distance equals the number of changed pairs',
          kendall_distance(['C', 'B', 'A'], ['A', 'B', 'C']) == len(reversal))

    # --- one alert, one real swap ------------------------------------------
    alert = Breakdown('spacing|A|B', 'spacing', 'warning', ('A', 'B'), 5.0,
                      gap_s=30.0)
    frames = [frame(0, ['B', 'A']), frame(10, ['B', 'A'], (alert,)),
              frame(20, ['A', 'B']), frame(30, ['A', 'B'])]
    result = evaluate_run(RunRecord(
        frames=frames, truth=TruthView({'A': 100.0, 'B': 200.0}),
        source_kind='TEST'))
    check('status is ok', result['status'] == 'ok', f'-> {result["status"]}')
    check('two of four frames match the observed order',
          result['landing_order_accuracy'] == 0.5,
          f'-> {result["landing_order_accuracy"]}')
    check('tau is neutral over one swap', result['kendall_tau'] == 0.0,
          f'-> {result["kendall_tau"]}')
    check('a correctly alerted swap has precision 1.0',
          result['breakdown_precision'] == 1.0)
    check('a correctly alerted swap has recall 1.0 (was 0.5 before the fix)',
          result['breakdown_recall'] == 1.0,
          f'-> {result["breakdown_recall"]}')
    check('the warning lead time is the later landing minus the alert time',
          result['warning_lead_time_s'] == 190.0,
          f'-> {result["warning_lead_time_s"]}')
    check('a correct alert produces no false alerts',
          result['false_alerts_per_hour'] == 0.0)
    check('one swap over 30 s is 2 flips per minute',
          result['order_flips_per_minute'] == 2.0,
          f'-> {result["order_flips_per_minute"]}')
    check('all frames are evaluated', result['frames'] == 4
          and result['frames_total'] == 4)

    # --- an alert with no real change --------------------------------------
    steady = [frame(t, ['A', 'B'], (alert,)) for t in (0, 10, 20, 30)]
    false_positive = evaluate_run(RunRecord(
        frames=steady, truth=TruthView({'A': 100.0, 'B': 200.0}),
        source_kind='TEST'))
    check('an alert without a change has precision 0.0',
          false_positive['breakdown_precision'] == 0.0,
          f'-> {false_positive["breakdown_precision"]}')
    check('there is no recall when nothing changed',
          false_positive['breakdown_recall'] is None)
    check('one false alert in 30 s is 120 per hour',
          false_positive['false_alerts_per_hour'] == 120.0,
          f'-> {false_positive["false_alerts_per_hour"]}')

    # --- empty states -------------------------------------------------------
    no_truth = evaluate_run(RunRecord(frames=frames, truth=None))
    check('no observed landings means no numbers',
          no_truth['status'] == 'no_truth'
          and 'landing_order_accuracy' not in no_truth)
    no_order = evaluate_run(RunRecord(
        frames=[frame(0, ['A'])], truth=TruthView({'A': 1.0, 'B': 2.0})))
    check('fewer than two comparable aircraft means no order',
          no_order['status'] == 'no_order' and 'kendall_tau' not in no_order,
          f'-> {no_order["status"]}')

    # --- denominators -------------------------------------------------------
    partial = evaluate_run(RunRecord(
        frames=[frame(0, ['A', 'B']), frame(10, ['A', 'B'])],
        truth=TruthView({'A': 100.0, 'B': 200.0, 'C': 300.0}),
        source_kind='TEST'))
    check('a frame missing an aircraft cannot be an exact match',
          partial['landing_order_accuracy'] == 0.0)
    check('accuracy over the common aircraft is still counted',
          partial['landing_order_accuracy_common'] == 1.0
          and partial['frames'] == 2,
          f'-> {partial["landing_order_accuracy_common"]}')

    duplicated = [OrderEntry(1, 'A#0', 'A', 100.0, 5.0, 0.9),
                  OrderEntry(2, 'A#1', 'A', 110.0, 5.0, 0.9),
                  OrderEntry(3, 'B#2', 'B', 200.0, 5.0, 0.9)]
    deduped = evaluate_run(RunRecord(
        frames=[Snapshot(t_s=0.0, order=tuple(duplicated))],
        truth=TruthView({'A': 100.0, 'B': 200.0}), source_kind='TEST'))
    check('a repeated callsign is scored once', deduped['status'] == 'ok'
          and deduped['aircraft'] == 2)
    return checker.finish()


if __name__ == '__main__':
    sys.exit(main())
