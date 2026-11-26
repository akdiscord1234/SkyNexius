"""Real ADS-B traffic from the OpenSky Network, as data for the simulation.

Two uses:

* **record** a real trace around the airport into a CSV file, and
* **replay / seed** that trace into the simulation, so that the aircraft the
  rule-based sequencer works on come from real ADS-B data instead of a
  hand-written scenario.

The OpenSky state vector is decoded into a small, simulation-friendly record:
``icao24``, ``callsign``, ``lat``/``lon`` [deg], ``alt_ft``, ``gs_kt``,
``trk_deg``, ``vs_fpm`` and ``on_ground``.

No BlueSky imports: the client, the trace format and the analysis helpers can be
tested without a simulation.
"""

from __future__ import annotations

import csv
import math
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

#: OpenSky REST endpoint for a snapshot of all state vectors.
OPENSKY_URL = 'https://opensky-network.org/api/states/all'

#: Unit conversions from the OpenSky payload.
_M_TO_FT = 1.0 / 0.3048
_MS_TO_KT = 1.0 / 0.514444
_MS_TO_FPM = 1.0 / 0.00508

#: Columns of a trace file.
TRACE_FIELDS = ('time_s', 'icao24', 'callsign', 'lat', 'lon', 'alt_ft',
                'gs_kt', 'trk_deg', 'vs_fpm', 'on_ground')


@dataclass(frozen=True)
class Traffic:
    """One ADS-B contact, in simulation units."""
    icao24: str
    callsign: str
    lat: float
    lon: float
    alt_ft: float
    gs_kt: float
    trk_deg: float
    vs_fpm: float
    on_ground: bool = False

    @classmethod
    def from_state(cls, state: list) -> 'Traffic | None':
        """Decode one OpenSky state vector, or ``None`` if it is unusable."""
        try:
            icao24, callsign = str(state[0]), str(state[1] or '').strip()
            lon, lat = float(state[5]), float(state[6])
            baro_alt, on_ground = float(state[7]), bool(state[8])
            velocity, track, vrate = (float(state[9]), float(state[10]),
                                      float(state[11]))
        except (IndexError, TypeError, ValueError):
            return None
        if not all(math.isfinite(value) for value in
                   (lat, lon, baro_alt, velocity, track, vrate)):
            return None
        return cls(icao24=icao24, callsign=callsign or icao24, lat=lat, lon=lon,
                   alt_ft=baro_alt * _M_TO_FT, gs_kt=velocity * _MS_TO_KT,
                   trk_deg=track % 360.0, vs_fpm=vrate * _MS_TO_FPM,
                   on_ground=on_ground)

    def as_row(self, time_s: float) -> dict:
        """Trace-file row for this contact."""
        return {'time_s': round(time_s, 2), 'icao24': self.icao24,
                'callsign': self.callsign, 'lat': round(self.lat, 6),
                'lon': round(self.lon, 6), 'alt_ft': round(self.alt_ft, 0),
                'gs_kt': round(self.gs_kt, 1), 'trk_deg': round(self.trk_deg, 1),
                'vs_fpm': round(self.vs_fpm, 0), 'on_ground': int(self.on_ground)}


class OpenSkyClient:
    """Minimal OpenSky Network client for a bounding box.

    Anonymous access works for a limited number of requests; pass a username
    and password (``opensky_user`` / ``opensky_password`` in settings.cfg) for
    your own quota.
    """

    def __init__(self, bbox: tuple[float, float, float, float],
                 timeout: float = 10.0, username: str | None = None,
                 password: str | None = None) -> None:
        self.bbox = bbox                      # (lat_min, lon_min, lat_max, lon_max)
        self.timeout = timeout
        self.auth = (username, password) if username else None

    def fetch(self) -> list[Traffic]:
        """Return the current traffic inside the bounding box.

        Uses only the standard library, so the project needs no extra
        dependency for live ADS-B data.
        """
        import base64
        import json
        from urllib.parse import urlencode
        from urllib.request import Request, urlopen

        lamin, lomin, lamax, lomax = self.bbox
        query = urlencode({'lamin': lamin, 'lomin': lomin,
                           'lamax': lamax, 'lomax': lomax})
        request = Request(f'{OPENSKY_URL}?{query}',
                          headers={'User-Agent': 'SkyNexius/1.0'})
        if self.auth:
            token = base64.b64encode(
                f'{self.auth[0]}:{self.auth[1]}'.encode()).decode()
            request.add_header('Authorization', f'Basic {token}')

        with urlopen(request, timeout=self.timeout) as response:
            if response.status != 200:
                raise RuntimeError(f'OpenSky returned {response.status}: '
                                   f'{response.reason}')
            payload = json.load(response) or {}

        states = payload.get('states') or []
        contacts = (Traffic.from_state(state) for state in states)
        return [contact for contact in contacts if contact is not None]


# ---------------------------------------------------------------------------
# Trace files
# ---------------------------------------------------------------------------
def write_trace(path: str | Path, samples: list[tuple[float, list[Traffic]]],
                meta: dict | None = None) -> Path:
    """Write ``[(time_s, [Traffic, ...]), ...]`` to a CSV trace file."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    header = [f'# SkyNexius ADS-B trace', f'# source=opensky recorded={stamp}']
    if meta:
        header.append('# ' + ' '.join(f'{key}={value}'
                                      for key, value in meta.items()))
    with path.open('w', newline='', encoding='utf-8') as handle:
        handle.write('\n'.join(header) + '\n')
        writer = csv.DictWriter(handle, fieldnames=TRACE_FIELDS)
        writer.writeheader()
        for time_s, contacts in samples:
            for contact in contacts:
                writer.writerow(contact.as_row(time_s))
    return path


def load_trace(path: str | Path) -> list[dict]:
    """Read a trace file into a list of rows (``time_s`` as float)."""
    rows: list[dict] = []
    with Path(path).open('r', newline='', encoding='utf-8') as handle:
        lines = (line for line in handle if not line.lstrip().startswith('#'))
        for row in csv.DictReader(lines):
            row['time_s'] = float(row['time_s'])
            for key in ('lat', 'lon', 'alt_ft', 'gs_kt', 'trk_deg', 'vs_fpm'):
                row[key] = float(row[key])
            row['on_ground'] = row['on_ground'] in ('1', 'True', 'true')
            rows.append(row)
    return rows


#: Where the recorded traces live, unless the caller says otherwise.
TRACE_FOLDER = Path(__file__).resolve().parents[1] / 'data' / 'adsb'


def describe_trace(path: str | Path) -> dict:
    """Summarise a trace file for the portal's data browser.

    Returns the file name, the number of rows and aircraft, the length of the
    recording and the callsigns it contains. Cheap enough to call on every
    refresh: the files are small (a few hundred rows).
    """
    file_path = Path(path)
    rows = load_trace(file_path)
    callsigns = sorted({row.get('callsign') or row.get('icao24') or ''
                        for row in rows})
    times = [float(row['time_s']) for row in rows if row.get('time_s')]
    duration = (max(times) - min(times)) if times else 0.0
    return {
        'path': str(file_path),
        'name': file_path.name,
        'rows': len(rows),
        'aircraft': len(callsigns),
        'callsigns': callsigns[:8],
        'duration_s': round(duration, 1),
        'size_kb': round(file_path.stat().st_size / 1024, 1),
        'ok': bool(rows),
    }


def list_traces(folder: str | Path | None = None) -> list[dict]:
    """Every trace file in ``folder``, summarised and sorted by name."""
    directory = Path(folder) if folder else TRACE_FOLDER
    if not directory.is_dir():
        return []
    traces = []
    for file_path in sorted(directory.glob('*.csv')):
        try:
            traces.append(describe_trace(file_path))
        except (OSError, ValueError, KeyError):
            # A malformed file must not take the whole browser down.
            traces.append({'path': str(file_path), 'name': file_path.name,
                           'rows': 0, 'aircraft': 0, 'callsigns': [],
                           'duration_s': 0.0, 'size_kb': 0.0, 'ok': False})
    return traces


def bbox_around(lat: float, lon: float,
                radius_nm: float) -> tuple[float, float, float, float]:
    """Bounding box (lat_min, lon_min, lat_max, lon_max) around a point."""
    dlat = radius_nm / 60.0
    dlon = dlat / max(math.cos(math.radians(lat)), 0.1)
    return lat - dlat, lon - dlon, lat + dlat, lon + dlon


def arrivals_from_trace(rows: list[dict], lat: float, lon: float,
                        radius_nm: float, min_alt_ft: float = 1200.0,
                        max_alt_ft: float = 20000.0,
                        min_gs_kt: float = 70.0,
                        local_only: bool = False) -> list[dict]:
    """First airborne sighting of every aircraft inside a radius.

    This is the demand that a trace contributes to the sequencing experiment:
    one entry per aircraft, with the position, altitude, speed and track it had
    when it was first seen near the airport.

    ``local_only`` keeps only aircraft with a US registration callsign (``N...``),
    i.e. the local general-aviation traffic of a small field. Airliners inbound
    to a nearby hub are *not* traffic of that field and must not be presented as
    such.
    """
    dlat = radius_nm / 60.0
    dlon = dlat / max(math.cos(math.radians(lat)), 0.1)
    seen: dict[str, dict] = {}
    for row in sorted(rows, key=lambda item: item['time_s']):
        key = row['callsign'] or row['icao24']
        if key in seen:
            continue
        if local_only and not key.upper().startswith('N'):
            continue
        if not (lat - dlat <= row['lat'] <= lat + dlat
                and lon - dlon <= row['lon'] <= lon + dlon):
            continue
        if row['on_ground'] or not (min_alt_ft <= row['alt_ft'] <= max_alt_ft):
            continue
        if row['gs_kt'] < min_gs_kt:
            continue
        seen[key] = dict(row)
    return list(seen.values())


# ---------------------------------------------------------------------------
# Recording (also usable from the shell)
# ---------------------------------------------------------------------------
def record(path: str | Path, bbox: tuple[float, float, float, float],
           minutes: float = 3.0, interval_s: float = 10.0,
           client: OpenSkyClient | None = None) -> Path:
    """Record a live trace for ``minutes`` minutes and write it to ``path``."""
    client = client or OpenSkyClient(bbox)
    samples: list[tuple[float, list[Traffic]]] = []
    started = time.time()
    deadline = started + minutes * 60.0
    while time.time() < deadline:
        try:
            contacts = client.fetch()
        except Exception as error:          # network hiccup: keep recording
            print('ADS-B fetch failed:', error)
            contacts = []
        samples.append((time.time() - started, contacts))
        print(f'  t+{time.time() - started:5.0f}s  contacts={len(contacts)}')
        time.sleep(interval_s)
    meta = {'bbox': ','.join(f'{value:.4f}' for value in bbox),
            'samples': len(samples),
            'contacts': sum(len(contacts) for _, contacts in samples)}
    return write_trace(path, samples, meta)


if __name__ == '__main__':
    import argparse

    parser = argparse.ArgumentParser(description='SkyNexius ADS-B trace tool')
    parser.add_argument('mode', choices=('record', 'inspect'))
    parser.add_argument('--file', default='scripts/data/adsb/n57_trace.csv')
    parser.add_argument('--lat', type=float, default=39.8305125)
    parser.add_argument('--lon', type=float, default=-75.7697536)
    parser.add_argument('--radius', type=float, default=25.0)
    parser.add_argument('--minutes', type=float, default=3.0)
    parser.add_argument('--interval', type=float, default=10.0)
    args = parser.parse_args()

    if args.mode == 'record':
        path = record(args.file, bbox_around(args.lat, args.lon, args.radius),
                      minutes=args.minutes, interval_s=args.interval)
        print('trace written to', path)
    else:
        rows = load_trace(args.file)
        arrivals = arrivals_from_trace(rows, args.lat, args.lon, args.radius)
        print(f'{len(rows)} rows, {len(arrivals)} aircraft first seen inside '
              f'{args.radius:g} nm:')
        for row in arrivals:
            print(f"  {row['callsign']:<9} t={row['time_s']:6.0f}s "
                  f"alt={row['alt_ft']:6.0f}ft gs={row['gs_kt']:4.1f}kt")

