"""Order checks: ranks, pairwise confidence, determinism, flips.

Run:  python tests/test_order.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from harness import Checker                                     # noqa: E402
from skynexius.engine import config as cfg                      # noqa: E402
from skynexius.engine.order import OrderModel                   # noqa: E402
from skynexius.engine.types import DEPARTURE, FINAL, Track      # noqa: E402


def track(name: str, eta_s: float, sigma_s: float,
          leg: str = FINAL) -> Track:
    return Track(track_id=name, callsign=name, is_ghost=False,
                 lat_deg=39.83, lon_deg=-75.77, alt_ft=1000.0, gs_kt=70.0,
                 trk_deg=226.0, vs_fpm=0.0, sigma_nm=0.05,
                 first_seen_s=0.0, last_seen_s=0.0, leg=leg,
                 eta_s=eta_s, eta_sigma_s=sigma_s)


def main() -> int:
    checker = Checker('ORDER')
    check = checker.check
    model = OrderModel(seed=7, settings=cfg.EngineSettings())

    result = model.rank([track('A', 100.0, 2.0), track('B', 110.0, 2.0)])
    check('two aircraft are ranked by ETA',
          result.entries[0].callsign == 'A'
          and result.entries[1].callsign == 'B',
          f'-> {[e.callsign for e in result.entries]}')
    pair = result.probability('A', 'B')
    check('a 10 s gap with 2 s sigma is a confident pair',
          pair is not None and pair > 0.99, f'-> {pair}')
    check('the reverse pair probability complements it',
          abs(result.probability('B', 'A') + pair - 1.0) < 1e-9)
    check('rank confidence is high', result.entries[0].confidence > 0.99,
          f'-> {result.entries[0].confidence:.3f}')
    check('the exact order is likely', result.exact_probability > 0.95)

    model.reset()
    tie = model.rank([track('A', 100.0, 15.0), track('B', 100.0, 15.0)])
    tie_probability = tie.probability('A', 'B')
    check('equal ETAs and large sigmas are a coin toss',
          tie_probability is not None and abs(tie_probability - 0.5) < 0.05,
          f'-> {tie_probability}')
    check('a tie has low rank confidence', tie.entries[0].confidence < 0.7,
          f'-> {tie.entries[0].confidence:.2f}')

    replay = OrderModel(seed=7, settings=cfg.EngineSettings())
    first = replay.rank([track('A', 100.0, 5.0), track('B', 120.0, 5.0),
                         track('C', 140.0, 5.0)])
    second = OrderModel(seed=7, settings=cfg.EngineSettings()).rank(
        [track('A', 100.0, 5.0), track('B', 120.0, 5.0), track('C', 140.0, 5.0)])
    check('the same seed and inputs give the same confidences',
          [round(e.confidence, 6) for e in first.entries]
          == [round(e.confidence, 6) for e in second.entries])

    swapped = replay.rank([track('A', 100.0, 5.0), track('C', 110.0, 5.0),
                           track('B', 130.0, 5.0)])
    check('one adjacent swap counts as one flip', swapped.flips == 1,
          f'-> {swapped.flips}')
    check('the order follows the new ETAs',
          [e.callsign for e in swapped.entries] == ['A', 'C', 'B'],
          f'-> {[e.callsign for e in swapped.entries]}')

    with_departure = model.rank([track('A', 100.0, 5.0),
                                 track('D', 0.0, 5.0, leg=DEPARTURE)])
    check('departures are not in the landing order',
          [e.callsign for e in with_departure.entries] == ['A'])

    single = model.rank([track('A', 100.0, 5.0)])
    check('a single aircraft is certain to be first',
          abs(single.entries[0].confidence - 1.0) < 1e-9
          and single.pairs == ())
    check('an empty picture produces an empty order', model.rank([]).entries == ())

    duplicates = OrderModel(seed=7,
                            settings=cfg.EngineSettings()).rank(
        [track('A', 100.0, 5.0), track('A', 120.0, 5.0),
         track('B', 140.0, 5.0)])
    check('a duplicated callsign is collapsed in the order',
          [entry.callsign for entry in duplicates.entries] == ['A', 'B'],
          f'-> {[entry.callsign for entry in duplicates.entries]}')
    check('collapsing a duplicate leaves no self pair',
          all(pair.a != pair.b for pair in duplicates.pairs))
    return checker.finish()


if __name__ == '__main__':
    sys.exit(main())
