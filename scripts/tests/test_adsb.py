"""Checks for the ADS-B module (decoding, trace files, demand extraction).

No network access is used: the live client is exercised through a recorded
state vector, which is exactly what the OpenSky API returns.

Run from the repository root with:  python scripts/tests/test_adsb.py
"""
import sys
import tempfile
from pathlib import Path

VERSION_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(VERSION_ROOT.parent))

from scripts.skynnexius.adsb import (  # noqa: E402
    Traffic, arrivals_from_trace, bbox_around, load_trace, write_trace)

ok = True


def check(label, cond, detail=''):
    global ok
    ok = ok and bool(cond)
    print(f'{"PASS" if cond else "FAIL"}  {label} {detail}')


# ------------------------------------------------------------ decoding
# One real-shaped OpenSky state vector (values in OpenSky units)
STATE = ['a481aa', 'N39NP   ', 'United States', 1795649150, 1795649150,
         -75.7485, 39.8601, 1028.7, False, 125.5, 44.5, 0.0, None, 1150.62,
         '3022', False, 0]
traffic = Traffic.from_state(STATE)
check('state decoded', traffic is not None and traffic.callsign == 'N39NP')
check('latitude/longitude', abs(traffic.lat - 39.8601) < 1e-6
      and abs(traffic.lon + 75.7485) < 1e-6)
check('altitude converted to feet', abs(traffic.alt_ft - 3375.0) < 5.0,
      f'-> {traffic.alt_ft:.0f} ft')
check('speed converted to knots', abs(traffic.gs_kt - 244.0) < 2.0,
      f'-> {traffic.gs_kt:.1f} kt')
check('track kept', abs(traffic.trk_deg - 44.5) < 1e-6)
check('invalid state ignored', Traffic.from_state(['x'] * 5) is None)
check('NaN state ignored',
      Traffic.from_state(['a', 'b', 'c', 0, 0, float('nan'), 39.0, 1000.0,
                          False, 100.0, 90.0, 0.0]) is None)

# ------------------------------------------------------------ trace files
with tempfile.TemporaryDirectory() as tmp:
    path = Path(tmp) / 'trace.csv'
    samples = [(0.0, [traffic]),
               (10.0, [traffic, Traffic('abc123', 'TEST1', 39.85, -75.78,
                                        4000.0, 120.0, 180.0, 0.0)])]
    write_trace(path, samples, meta={'bbox': '1,2,3,4'})
    rows = load_trace(path)
    check('trace round trip', len(rows) == 3, f'-> {len(rows)} rows')
    check('time column parsed', [row['time_s'] for row in rows] == [0.0, 10.0, 10.0])
    check('values parsed as floats',
          isinstance(rows[0]['alt_ft'], float) and rows[0]['on_ground'] is False)
    check('header written', path.read_text(encoding='utf-8').startswith(
        '# SkyNexius ADS-B trace'))

# ------------------------------------------------------- demand extraction
rows = [
    # inside the radius, high and fast: counts
    dict(time_s=0.0, icao24='1', callsign='IN1', lat=39.85, lon=-75.78,
         alt_ft=4000.0, gs_kt=120.0, trk_deg=180.0, vs_fpm=0.0, on_ground=False),
    # second sighting of the same aircraft: ignored (first one wins)
    dict(time_s=10.0, icao24='1', callsign='IN1', lat=39.84, lon=-75.77,
         alt_ft=3500.0, gs_kt=110.0, trk_deg=180.0, vs_fpm=-500.0,
         on_ground=False),
    # on the ground: ignored
    dict(time_s=0.0, icao24='2', callsign='GND1', lat=39.83, lon=-75.77,
         alt_ft=435.0, gs_kt=10.0, trk_deg=0.0, vs_fpm=0.0, on_ground=True),
    # too low: ignored
    dict(time_s=0.0, icao24='3', callsign='LOW1', lat=39.83, lon=-75.77,
         alt_ft=800.0, gs_kt=90.0, trk_deg=0.0, vs_fpm=0.0, on_ground=False),
    # outside the radius: ignored
    dict(time_s=0.0, icao24='4', callsign='FAR1', lat=40.50, lon=-75.77,
         alt_ft=9000.0, gs_kt=250.0, trk_deg=0.0, vs_fpm=0.0, on_ground=False),
]
demand = arrivals_from_trace(rows, 39.8305125, -75.7697536, 15.0)
check('demand keeps only valid arrivals', len(demand) == 1,
      f'-> {[row["callsign"] for row in demand]}')
check('demand keeps the first sighting',
      demand and demand[0]['alt_ft'] == 4000.0 and demand[0]['time_s'] == 0.0)

# ------------------------------------------------------------ bounding box
lamin, lomin, lamax, lomax = bbox_around(39.83, -75.77, 10.0)
check('bounding box around the airport',
      lamin < 39.83 < lamax and lomin < -75.77 < lomax)
check('bounding box size', abs((lamax - lamin) - 20.0 / 60.0) < 1e-6)

print('\nADS-B CHECKS', 'PASSED' if ok else 'FAILED')
sys.exit(0 if ok else 1)
