"""Leg classifier checks: nominal legs, off-pattern traffic, hysteresis.

Run:  python tests/test_classifier.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from harness import Checker                                     # noqa: E402
from skynexius.engine import config as cfg                      # noqa: E402
from skynexius.engine.airport import PatternGeometry            # noqa: E402
from skynexius.engine.classifier import LegClassifier           # noqa: E402
from skynexius.engine.types import (BASE, DOWNWIND, ENTRY, FINAL,  # noqa: E402
                                    UNKNOWN, Track)

SETTINGS = cfg.EngineSettings()
GEOMETRY = PatternGeometry(cfg.get_airport('N57'), SETTINGS)


def track(name: str, point, heading_deg: float, alt_ft: float,
          gs_kt: float = 90.0, on_ground: bool = False) -> Track:
    lat, lon = GEOMETRY.to_latlon(point)
    return Track(track_id=name, callsign=name, is_ghost=False,
                 lat_deg=lat, lon_deg=lon, alt_ft=alt_ft, gs_kt=gs_kt,
                 trk_deg=heading_deg, vs_fpm=0.0, sigma_nm=0.05,
                 first_seen_s=0.0, last_seen_s=0.0, on_ground=on_ground)


def main() -> int:
    checker = Checker('LEG CLASSIFIER')
    check = checker.check
    classifier = LegClassifier(GEOMETRY, SETTINGS)
    heading = GEOMETRY.heading_deg

    final = track('F1', (-0.5 * GEOMETRY.u[0], -0.5 * GEOMETRY.u[1]),
                  heading, GEOMETRY.elevation_ft + 180.0, 70.0)
    leg, confidence = classifier.classify(final)
    check('short final is FINAL', leg == FINAL, f'-> {leg}')
    check('short final is confident', confidence > 0.8, f'-> {confidence:.2f}')

    mid_downwind = ((GEOMETRY.downwind_start[0] + GEOMETRY.abeam[0]) / 2,
                    (GEOMETRY.downwind_start[1] + GEOMETRY.abeam[1]) / 2)
    downwind = track('D1', mid_downwind, heading + 180.0,
                     GEOMETRY.pattern_alt_ft)
    check('downwind leg is DOWNWIND',
          classifier.classify(downwind)[0] == DOWNWIND)
    check('downwind leg is confident',
          classifier.classify(downwind)[1] > 0.8)

    mid_base = ((GEOMETRY.abeam[0] + GEOMETRY.final_fix[0]) / 2,
                (GEOMETRY.abeam[1] + GEOMETRY.final_fix[1]) / 2)
    base = track('B1', mid_base, heading + 90.0, GEOMETRY.pattern_alt_ft - 120.0)
    check('base leg is BASE', classifier.classify(base)[0] == BASE)

    entry = track('E1', GEOMETRY.entry_join, heading + 180.0,
                  GEOMETRY.pattern_alt_ft)
    check('entry leg is ENTRY', classifier.classify(entry)[0] == ENTRY)

    far = track('X1', (5.0, -3.0), heading, 8000.0, 140.0)
    check('traffic far from the pattern is UNKNOWN',
          classifier.classify(far)[0] == UNKNOWN)
    grounded = track('G1', (-0.1, 0.0), heading, GEOMETRY.elevation_ft, 5.0,
                     on_ground=True)
    check('an aircraft on the ground is UNKNOWN',
          classifier.classify(grounded)[0] == UNKNOWN)
    overflight = track('O1', (0.2, 0.3), heading + 140.0,
                       GEOMETRY.pattern_alt_ft + 3000.0, 120.0)
    check('a high overflight is UNKNOWN',
          classifier.classify(overflight)[0] == UNKNOWN)

    # Hysteresis: one noisy sample must not relabel the aircraft.
    classifier.legs['H1'] = BASE
    hysteresis = track('H1', (-0.5 * GEOMETRY.u[0], -0.5 * GEOMETRY.u[1]),
                       heading, GEOMETRY.elevation_ft + 180.0, 70.0)
    first = classifier.classify(hysteresis)[0]
    second = classifier.classify(hysteresis)[0]
    check('one update keeps the previous leg', first == BASE, f'-> {first}')
    check('the second consistent update accepts the new leg',
          second == FINAL, f'-> {second}')

    # A confident mislabel is still a mislabel: BASE geometry keeps winning.
    classifier.reset()
    check('reset clears the hysteresis memory', classifier.legs == {})
    return checker.finish()


if __name__ == '__main__':
    sys.exit(main())
