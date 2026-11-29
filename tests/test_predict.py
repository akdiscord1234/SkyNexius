"""Predictor checks: ETA scale, sigma behaviour, baselines.

Run:  python tests/test_predict.py
"""

from __future__ import annotations

import sys
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from harness import Checker                                     # noqa: E402
from skynexius.engine import config as cfg                      # noqa: E402
from skynexius.engine.airport import PatternGeometry            # noqa: E402
from skynexius.engine.models import get_model                   # noqa: E402
from skynexius.engine.types import DEPARTURE, DOWNWIND, FINAL, Track  # noqa: E402

SETTINGS = cfg.EngineSettings()
GEOMETRY = PatternGeometry(cfg.get_airport('N57'), SETTINGS)
PHYSICS = get_model('physics')
RULES = get_model('rules')
FCFS = get_model('fcfs')


def track(name: str, leg: str, distance_nm: float, gs_kt: float,
          first_seen_s: float = 0.0) -> Track:
    """A track ``distance_nm`` from the threshold, on the final centreline."""
    point = (-GEOMETRY.u[0] * distance_nm, -GEOMETRY.u[1] * distance_nm)
    lat, lon = GEOMETRY.to_latlon(point)
    return Track(track_id=name, callsign=name, is_ghost=False, lat_deg=lat,
                 lon_deg=lon, alt_ft=GEOMETRY.glide_altitude_ft(distance_nm),
                 gs_kt=gs_kt, trk_deg=GEOMETRY.heading_deg, vs_fpm=-500.0,
                 sigma_nm=0.05, first_seen_s=first_seen_s, last_seen_s=0.0,
                 leg=leg, leg_confidence=1.0)


def main() -> int:
    checker = Checker('PREDICTORS')
    check = checker.check
    now = 100.0

    straight = PHYSICS.predict(track('A', FINAL, 2.0, 70.0), GEOMETRY,
                               SETTINGS, now)
    expected = now + 2.0 / 70.0 * 3600.0
    check('constant-speed final ETA is path / speed',
          abs(straight.eta_s - expected) < 0.01,
          f'-> {straight.eta_s:.2f} vs {expected:.2f}')
    check('the ETA has a positive sigma', straight.sigma_s > 0.0,
          f'-> {straight.sigma_s:.2f}')

    near = PHYSICS.predict(track('B', FINAL, 1.0, 70.0), GEOMETRY, SETTINGS, now)
    far = PHYSICS.predict(track('C', FINAL, 4.0, 70.0), GEOMETRY, SETTINGS, now)
    check('uncertainty grows with distance', far.sigma_s > near.sigma_s,
          f'-> {near.sigma_s:.1f} vs {far.sigma_s:.1f}')

    slow = PHYSICS.predict(track('D', FINAL, 2.0, 55.0), GEOMETRY, SETTINGS, now)
    check('on final the speed is floored at the approach speed',
          abs(slow.eta_s - straight.eta_s) < 0.01,
          f'-> {slow.eta_s:.1f} vs {straight.eta_s:.1f}')

    downwind = PHYSICS.predict(track('E', DOWNWIND, 2.0, 90.0), GEOMETRY,
                               SETTINGS, now)
    check('a downwind aircraft has a longer path than a final one',
          downwind.eta_s > straight.eta_s, f'-> {downwind.eta_s:.1f}')

    departure = PHYSICS.predict(track('F', DEPARTURE, 1.0, 90.0), GEOMETRY,
                                SETTINGS, now)
    check('a departure has no threshold time', departure.eta_s is None)

    early = FCFS.predict(track('G', FINAL, 3.0, 70.0, first_seen_s=0.0),
                         GEOMETRY, SETTINGS, now)
    late = FCFS.predict(track('H', FINAL, 1.0, 70.0, first_seen_s=50.0),
                        GEOMETRY, SETTINGS, now)
    check('FCFS orders by first appearance, not by distance',
          early.eta_s < late.eta_s,
          f'-> {early.eta_s:.0f} vs {late.eta_s:.0f}')

    final_rules = RULES.predict(track('I', FINAL, 2.0, 70.0), GEOMETRY,
                                SETTINGS, now)
    downwind_rules = RULES.predict(track('J', DOWNWIND, 2.0, 70.0), GEOMETRY,
                                   SETTINGS, now)
    check('rules put final ahead of downwind',
          final_rules.eta_s < downwind_rules.eta_s,
          f'-> {final_rules.eta_s:.0f} vs {downwind_rules.eta_s:.0f}')

    # --- final-approach deceleration (audit finding F4) --------------------
    for gs_kt, expected_s in ((70.0, 102.857), (90.0, 90.0),
                              (120.0, 75.789), (140.0, 68.571)):
        pred = PHYSICS.predict(track(f'K{gs_kt:.0f}', FINAL, 2.0, gs_kt),
                               GEOMETRY, SETTINGS, 0.0)
        check(f'{gs_kt:.0f} kt on final decelerates to the approach speed',
              abs(pred.eta_s - expected_s) < 0.01,
              f'-> {pred.eta_s:.3f} vs {expected_s}')
    constant = PHYSICS.predict(
        track('K120C', FINAL, 2.0, 120.0), GEOMETRY,
        replace(SETTINGS, model_final_deceleration=False), 0.0)
    check('the deceleration model can be disabled for comparison',
          abs(constant.eta_s - 60.0) < 0.01, f'-> {constant.eta_s:.3f}')
    return checker.finish()


if __name__ == '__main__':
    sys.exit(main())
