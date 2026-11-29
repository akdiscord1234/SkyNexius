"""Geometry and runway-frame checks.

Run:  python tests/test_geo.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from harness import Checker                                    # noqa: E402
from skynexius.engine import config as cfg                     # noqa: E402
from skynexius.engine import geo                               # noqa: E402
from skynexius.engine.airport import PatternGeometry           # noqa: E402


def main() -> int:
    checker = Checker('GEOMETRY')
    check = checker.check

    check('one minute of latitude is one nautical mile',
          abs(geo.distance_nm(39.0, -75.0, 39.0 + 1 / 60.0, -75.0) - 1.0) < 0.002)
    check('bearing to the north is 0', abs(geo.bearing_deg(39.0, -75.0,
                                                           39.01, -75.0)) < 0.5)
    check('bearing to the east is 90', abs(geo.bearing_deg(39.0, -75.0,
                                                           39.0, -74.99) - 90.0) < 0.5)
    check('wrap180 maps 190 to -170', geo.wrap180(190.0) == -170.0)
    check('wrap180 keeps 180', geo.wrap180(180.0) == 180.0)
    check('wrap360 maps -10 to 350', geo.wrap360(-10.0) == 350.0)

    north, east = geo.offset_nm(39.0, -75.0, 39.0 + 0.01, -75.0 + 0.01)
    lat, lon = geo.latlon_from_offset(39.0, -75.0, north, east)
    check('offset and latlon round-trip', abs(lat - 39.01) < 1e-9
          and abs(lon - (-74.99)) < 1e-9)
    check('one degree of longitude is shorter than one of latitude',
          east < north, f'-> east {east:.3f} north {north:.3f}')

    check('point one nm above a segment',
          abs(geo.distance_point_to_segment_nm((0.0, 1.0), (0.0, 0.0),
                                               (1.0, 0.0)) - 1.0) < 1e-9)
    check('point beyond a segment measures to its end',
          abs(geo.distance_point_to_segment_nm((2.0, 0.0), (0.0, 0.0),
                                               (1.0, 0.0)) - 1.0) < 1e-9)
    check('path length follows the waypoints',
          abs(geo.path_length_nm((0.0, 0.0), [(0.0, 1.0), (1.0, 1.0)]) - 2.0) < 1e-9)

    settings = cfg.EngineSettings()
    airport = cfg.get_airport('N57')
    geometry = PatternGeometry(airport, settings)
    check('pattern altitude is field + 1000 ft',
          abs(geometry.pattern_alt_ft - 1435.2) < 0.05,
          f'-> {geometry.pattern_alt_ft}')
    along, lateral = geometry.along_lateral(*geometry.to_latlon(geometry.abeam))
    check('abeam is on the pattern side of the runway', lateral > 0.8,
          f'-> lateral {lateral:.3f}')
    check('abeam is level with the threshold', abs(along) < 0.02,
          f'-> along {along:.3f}')
    check('downwind start is beyond the departure end',
          geometry.downwind_start[0] * geometry.u[0]
          + geometry.downwind_start[1] * geometry.u[1] > 1.3)
    check('final fix is before the threshold',
          geometry.final_fix[0] * geometry.u[0]
          + geometry.final_fix[1] * geometry.u[1] < -0.7)
    check('four airborne legs have paths', len(geometry.leg_paths()) == 4)
    check('entry route has four waypoints',
          len(geometry.waypoints_from('ENTRY', geometry.entry_join)) == 4)
    check('a departure has no predicted threshold time',
          geometry.waypoints_from('DEPARTURE', (0.0, 0.0)) is None)
    check('glide path is 318 ft per nm', abs(geometry.glide_altitude_ft(2.0)
                                             - 636.0) < 0.1)
    check('glide path is capped at pattern altitude',
          abs(geometry.glide_altitude_ft(10.0) - geometry.pattern_alt_ft) < 0.1)
    lat, lon = geometry.to_latlon(geometry.threshold)
    check('threshold round-trip', abs(lat - 39.834051) < 1e-9
          and abs(lon + 75.765046) < 1e-9)
    return checker.finish()


if __name__ == '__main__':
    sys.exit(main())
