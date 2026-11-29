"""Breakdown detector checks: severity, hysteresis, cooldown, stable ids.

Run:  python tests/test_breakdown.py
"""

from __future__ import annotations

import sys
from dataclasses import replace
from math import erf, sqrt
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from harness import Checker                                     # noqa: E402
from skynexius.engine import config as cfg                      # noqa: E402
from skynexius.engine.breakdown import BreakdownDetector        # noqa: E402
from skynexius.engine.order import OrderResult                  # noqa: E402
from skynexius.engine.types import (CAUTION, DOWNWIND, FINAL,   # noqa: E402
                                    INFO, WARNING, OrderEntry,
                                    PairConfidence, Track)

SETTINGS = cfg.EngineSettings()


def order_of(items: list[tuple[str, float]], sigma_s: float = 5.0) -> OrderResult:
    """Build an order result from (callsign, eta_s) pairs."""
    entries = tuple(OrderEntry(rank=index + 1, track_id=name, callsign=name,
                               eta_s=eta_s, eta_sigma_s=sigma_s,
                               confidence=0.9)
                    for index, (name, eta_s) in enumerate(items))
    pairs = []
    for i in range(len(items)):
        for j in range(i + 1, len(items)):
            gap = items[j][1] - items[i][1]
            spread = sqrt(2.0) * sigma_s
            probability = 0.5 * (1.0 + erf(gap / (spread * sqrt(2.0))))
            pairs.append(PairConfidence(items[i][0], items[j][0], probability))
    return OrderResult(entries=entries, pairs=tuple(pairs),
                       exact_probability=0.9, flips=0)


def report_track(name: str = 'N9') -> Track:
    return Track(track_id=name, callsign=name, is_ghost=False,
                 lat_deg=39.83, lon_deg=-75.77, alt_ft=1000.0, gs_kt=70.0,
                 trk_deg=226.0, vs_fpm=0.0, sigma_nm=0.05,
                 first_seen_s=0.0, last_seen_s=0.0, leg=FINAL,
                 leg_hint=DOWNWIND)


def run(detector: BreakdownDetector, order: OrderResult, updates: int,
        now0: float = 0.0, tracks: list[Track] | None = None,
        runway_free_at_s: float = 0.0):
    """Run ``updates`` identical updates and return the last result."""
    result = ()
    for step in range(updates):
        result = detector.update(now0 + step, tracks or [], order,
                                 runway_free_at_s)
    return result


def main() -> int:
    checker = Checker('BREAKDOWN DETECTOR')
    check = checker.check

    tight = order_of([('A', 100.0), ('B', 130.0)])
    detector = BreakdownDetector(SETTINGS)
    first = run(detector, tight, 1)
    second = run(detector, tight, 1, now0=1.0)
    check('a 30 s gap is not reported on the first update', first == ())
    check('a 30 s gap becomes a warning after two updates',
          len(second) == 1 and second[0].severity == WARNING,
          f'-> {[(b.kind, b.severity) for b in second]}')
    check('the warning keeps a stable id',
          second[0].breakdown_id == 'spacing|B|A',
          f'-> {second[0].breakdown_id}')
    third = run(detector, tight, 1, now0=2.0)
    check('the warning is not re-raised during the cooldown',
          third and third[0].severity == CAUTION,
          f'-> {[b.severity for b in third]}')

    mild = order_of([('A', 100.0), ('B', 170.0)])
    detector = BreakdownDetector(SETTINGS)
    alerts = run(detector, mild, 2)
    check('a 70 s gap is a caution, not a warning',
          len(alerts) == 1 and alerts[0].severity == CAUTION,
          f'-> {[(b.kind, b.severity) for b in alerts]}')

    roomy = order_of([('A', 100.0), ('B', 300.0)])
    detector = BreakdownDetector(SETTINGS)
    check('a 200 s gap raises nothing', run(detector, roomy, 5) == ())

    runway = order_of([('A', 50.0), ('B', 300.0)])
    detector = BreakdownDetector(SETTINGS)
    runway_alerts = run(detector, runway, 2, runway_free_at_s=100.0)
    check('an arrival before the runway is free is a warning',
          any(b.kind == 'runway' and b.severity == WARNING
              for b in runway_alerts),
          f'-> {[(b.kind, b.severity) for b in runway_alerts]}')

    unstable = order_of([('A', 100.0), ('B', 101.0)], sigma_s=15.0)
    detector = BreakdownDetector(SETTINGS)
    unstable_alerts = run(detector, unstable, 2)
    check('an unstable adjacent pair is reported as info',
          any(b.kind == 'order' and b.severity == INFO
              for b in unstable_alerts),
          f'-> {[(b.kind, b.severity, b.probability) for b in unstable_alerts]}')

    detector = BreakdownDetector(SETTINGS)
    mismatch = run(detector, order_of([('A', 100.0), ('B', 300.0)]), 2,
                   tracks=[report_track()])
    check('a radio call that contradicts the track is a caution',
          any(b.kind == 'report' and b.severity == CAUTION
              for b in mismatch),
          f'-> {[(b.kind, b.severity) for b in mismatch]}')
    check('the mismatch alert carries both legs',
          any(b.hint == DOWNWIND and b.observed_leg == FINAL
              for b in mismatch))

    detector = BreakdownDetector(SETTINGS)
    run(detector, tight, 2)
    still = run(detector, OrderResult(), 1, now0=2.0)
    check('an alert survives one clear update', len(still) == 1)
    cleared = run(detector, OrderResult(), SETTINGS.deescalate_updates - 1,
                  now0=3.0)
    check('an alert clears after the de-escalation window', cleared == (),
          f'-> {[(b.kind, b.severity) for b in cleared]}')

    # --- severity downgrade must not hide an ongoing alert -----------------
    detector = BreakdownDetector(replace(SETTINGS, warning_cooldown_s=0.0))
    run(detector, tight, 2)                       # active warning
    first_mild = run(detector, mild, 1, now0=2.0)
    second_mild = run(detector, mild, 1, now0=3.0)
    later_mild = run(detector, mild, 4, now0=4.0)
    check('a lower severity is confirmed before it is accepted',
          len(first_mild) == 1 and first_mild[0].severity == WARNING,
          f'-> {[(b.kind, b.severity) for b in first_mild]}')
    check('the alert downgrades instead of disappearing',
          len(second_mild) == 1 and second_mild[0].severity == CAUTION,
          f'-> {[(b.kind, b.severity) for b in second_mild]}')
    check('the caution keeps being reported while it persists',
          len(later_mild) == 1 and later_mild[0].severity == CAUTION,
          f'-> {[(b.kind, b.severity) for b in later_mild]}')

    detector.reset()
    check('reset clears the detector', detector.update(
        0.0, [], OrderResult(), 0.0) == ())
    return checker.finish()


if __name__ == '__main__':
    sys.exit(main())
