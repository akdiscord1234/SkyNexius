"""SkyNexius scenario builder: an **arrival** scenario.

The scenario creates a stream of inbound aircraft that converge on one runway
from different directions, distances, altitudes and speeds. The FCFS arrival
layer (``plugins/skynexius_sequencing.py``) then takes over: it detects when an
aircraft enters the sequencing area, sequences them first-come-first-served and
controls their approach so that they reach their landing slots.

The geometry is computed with the BlueSky Python API (navigation database for the
airport and runway thresholds) and written as a regular timestamped scenario
file, the native way to initialise a BlueSky simulation (``IC <file>``).

Scenario file format: ``HH:MM:SS.hh>COMMAND``, one command per line, as read by
``bluesky.stack.simstack.readscn``.
"""

from __future__ import annotations

import math
from pathlib import Path

import bluesky as bs

try:                                    # imported as part of the project package
    from scripts.skynnexius import config as cfg
    from scripts.skynnexius.config import runway_threshold
    from scripts.skynnexius.pattern import PatternGeometry
except ImportError:                     # run directly from this folder
    from skynnexius import config as cfg
    from skynnexius.config import runway_threshold
    from skynnexius.pattern import PatternGeometry

# --- Scenario parameters ---------------------------------------------------

#: Airport the arrivals fly to. ``None`` means the airport configured in
#: settings.cfg (see :func:`skynnexius.config.airport`).
AIRPORT: str | None = None

#: Arrival runway. ``None`` means the preferred runway of that airport.
ARRIVAL_RUNWAY: str | None = None

#: Distance of the initial approach fix from the threshold [nm].
IAF_DISTANCE_NM = 7.0

#: One entry per inbound aircraft:
#: (callsign, type, bearing offset from the approach direction [deg], entry
#:  distance [nm], initial altitude [ft], initial speed [kt CAS], spawn time [s])
#:
#: The bearing offset is measured from the approach track (the reciprocal of the
#: runway heading), so the same scenario works for any runway and airport:
#: negative offsets come from the left of the centreline, positive from the right.
FLIGHTS = (
    ('SNX01', 'A320', -15.0, 22.0, 6000, 220, 0.0),
    ('SNX02', 'B738', 3.0, 26.0, 7000, 230, 20.0),
    ('SNX03', 'E190', -30.0, 30.0, 7000, 220, 40.0),
    ('SNX04', 'A319', 20.0, 34.0, 8000, 230, 60.0),
    ('SNX05', 'B744', -5.0, 38.0, 9000, 240, 80.0),
    ('SNX06', 'B737', 30.0, 42.0, 8000, 230, 100.0),
)

#: Simulation time [s] at which the radar view is pointed at the arrival stream.
VIEW_TIME = 8.0

#: One entry per aircraft of the VFR pattern scenario used by the pilot model:
#: (callsign, type, spawn time [s]). The entry position is derived from the
#: pattern geometry so that each aircraft flies a 45 degree downwind entry.
PATTERN_FLIGHTS = (
    ('SNX01', 'C172', 0.0),
    ('SNX02', 'C172', 30.0),
    ('SNX03', 'E190', 55.0),      # faster traffic, capped to pattern speeds
    ('SNX04', 'C172', 85.0),
    ('SNX05', 'E190', 110.0),
    ('SNX06', 'C172', 135.0),
)

#: Straight-in arrivals mixed into the pattern: (callsign, type, spawn [s],
#: distance on final [nm]). They enter established on final, which is what makes
#: the pattern traffic yield to them (14 CFR 91.113(g)).
PATTERN_STRAIGHT_IN = (
    ('SNX07', 'C172', 45.0, 3.0),
    ('SNX08', 'C172', 100.0, 2.5),
)

#: How far outside the downwind leg the aircraft start, and how they are spread
#: along it [nm].
PATTERN_ENTRY_OUTSIDE_NM = 1.1
PATTERN_ENTRY_SPREAD_NM = 0.35

#: Zoom level of the radar view: the view spans roughly 1/zoom degrees.
VIEW_ZOOM = 0.8

#: Name of the generated scenario file (without extension).
SCENARIO_NAME = 'skynexius_arrivals'

#: Default output directory: ``<this folder>/scenario``.
DEFAULT_OUTPUT_DIR = Path(__file__).resolve().parent / 'scenario'


def _time2txt(time: float) -> str:
    """Convert a simulation time in seconds to a BlueSky scenario timestamp."""
    hours, remainder = divmod(time, 3600.0)
    minutes, seconds = divmod(remainder, 60.0)
    return f'{int(hours):02d}:{int(minutes):02d}:{seconds:05.2f}'


def _offset(lat: float, lon: float, bearing_deg: float,
            distance_nm: float) -> tuple[float, float]:
    """Position ``distance_nm`` away from (lat, lon) along ``bearing_deg``."""
    distance_rad = distance_nm / 60.0
    bearing_rad = math.radians(bearing_deg)
    lat2 = lat + distance_rad * math.cos(bearing_rad)
    lon2 = lon + distance_rad * math.sin(bearing_rad) / math.cos(math.radians(lat))
    return lat2, lon2


def _initial_heading(lat0: float, lon0: float,
                     lat1: float, lon1: float) -> float:
    """Initial true heading from point 0 to point 1 [deg]."""
    dlat = lat1 - lat0
    dlon = (lon1 - lon0) * math.cos(math.radians(lat0))
    return math.degrees(math.atan2(dlon, dlat)) % 360.0


def build_scenario(output_dir: str | Path | None = None,
                   airport: str | None = None,
                   algorithm: str | None = None,
                   seed: int | None = None) -> Path:
    """Write the scenario of the configured airport and algorithm.

    ``algorithm`` selects the traffic that matches the sequencing model:
    ``FCFS`` (the central-sequencer reference) gets a straight-in arrival
    stream, ``RULES`` (pilots at a non-towered field) gets a VFR traffic
    pattern with light aircraft.
    """
    algorithm = (algorithm or cfg.SEQUENCING_ALGORITHM).upper()
    if algorithm == 'RULES':
        return build_pattern_scenario(output_dir=output_dir, airport=airport)
    return build_straight_in_scenario(output_dir=output_dir, airport=airport,
                                      seed=seed)


def build_straight_in_scenario(output_dir: str | Path | None = None,
                               airport: str | None = None,
                               seed: int | None = None) -> Path:
    """Write the SkyNexius arrival scenario file and return its path.

    Arguments:
    - output_dir: folder to write the scenario to (default: ``scenario/`` next
      to this file)
    - airport: ICAO code to build the scenario for (default: :data:`AIRPORT`)
    """
    airport = (airport or AIRPORT or cfg.airport()).upper()
    runway = ARRIVAL_RUNWAY or cfg.default_runway(airport)
    thr_lat, thr_lon, thr_hdg = runway_threshold(bs.navdb, airport, runway)

    # Final approach fix on the extended centreline, IAF_DISTANCE_NM out
    approach_hdg = (thr_hdg + 180.0) % 360.0
    iaf_lat, iaf_lon = _offset(thr_lat, thr_lon, approach_hdg, IAF_DISTANCE_NM)

    lines = [
        '# SkyNexius arrival scenario (generated by scenario_builder.py)',
        f'# Airport: {airport} ({cfg.airport_info(airport)["name"]}), '
        f'arrival runway {runway} '
        f'(threshold {thr_lat:.4f}, {thr_lon:.4f}, heading {thr_hdg:.0f})',
        f'# Traffic: {len(FLIGHTS)} inbound aircraft converging on the runway',
    ]

    for acid, actype, offset, distance, alt, spd, spawn in FLIGHTS:
        if seed is not None:
            rng = _rng(seed, acid)
            distance += rng.uniform(-3.0, 3.0)
            alt += rng.choice((-500.0, 0.0, 500.0))
            spd += rng.choice((-10.0, 0.0, 10.0))
            spawn += rng.uniform(0.0, 15.0)
        bearing = (approach_hdg + offset) % 360.0
        lat, lon = _offset(thr_lat, thr_lon, bearing, distance)
        heading = _initial_heading(lat, lon, iaf_lat, iaf_lon)
        stamp = _time2txt(spawn)
        lines += [
            f'# {acid} ({actype}): {distance:g} nm at {bearing:g} deg, '
            f'{alt} ft, {spd} kt, spawn at {spawn:g} s',
            f'{stamp}>CRE {acid},{actype},{lat:.5f},{lon:.5f},'
            f'{heading:.1f},{alt},{spd}',
            f'{stamp}>ADDWPT {acid},{iaf_lat:.5f},{iaf_lon:.5f}',
            f'{stamp}>ADDWPT {acid},{thr_lat:.5f},{thr_lon:.5f}',
            f'{stamp}>LNAV {acid},ON',
            f'{stamp}>ALT {acid},{alt}',
            f'{stamp}>SPD {acid},{spd}',
        ]

    stamp = _time2txt(VIEW_TIME)
    lines += [
        # Pan with coordinates: small fields such as N57 are not in the nav database
        f'{stamp}>PAN {thr_lat:.5f},{thr_lon:.5f}',
        f'{stamp}>ZOOM {VIEW_ZOOM:g}',
        f'{stamp}>SWRAD APT 2',
        f'{stamp}>ECHO SkyNexius: {len(FLIGHTS)} arrivals for {airport} '
        f'runway {runway}',
    ]

    outdir = Path(output_dir) if output_dir is not None else DEFAULT_OUTPUT_DIR
    outdir.mkdir(parents=True, exist_ok=True)
    path = outdir / f'{SCENARIO_NAME}.scn'
    path.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    return path


def _rng(seed: int, acid: str):
    """Deterministic random generator per aircraft and seed."""
    import random
    return random.Random(f'{seed}:{acid}')


def build_pattern_scenario(output_dir: str | Path | None = None,
                           airport: str | None = None) -> Path:
    """Write the VFR traffic-pattern scenario of the pilot model.

    Every aircraft starts just outside the downwind leg, upwind of the entry
    midpoint, so that it flies a 45 degree entry, then downwind, base and final
    at pattern altitude - the way a pilot joins at a field without a tower.
    """
    airport = (airport or AIRPORT or cfg.airport()).upper()
    runway = ARRIVAL_RUNWAY or cfg.default_runway(airport)
    threshold = runway_threshold(bs.navdb, airport, runway)
    info = cfg.airport_info(airport)
    geometry = PatternGeometry((threshold[0], threshold[1]), threshold[2],
                               elevation_ft=info.get('elevation_ft', 0.0))

    lines = [
        '# SkyNexius VFR pattern scenario (generated by scenario_builder.py)',
        f'# Airport: {airport} ({info["name"]}), runway {runway}, '
        f'pattern altitude {geometry.pattern_alt_ft:.0f} ft',
        f'# Traffic: {len(PATTERN_FLIGHTS)} light aircraft entering the pattern',
    ]

    for index, (acid, actype, spawn) in enumerate(PATTERN_FLIGHTS):
        start = (geometry.downwind_start
                 + geometry.left * PATTERN_ENTRY_OUTSIDE_NM
                 + geometry.u * (0.5 + PATTERN_ENTRY_SPREAD_NM * index))
        lat, lon = geometry.latlon(start)
        join_lat, join_lon = geometry.latlon(geometry.entry_join)
        heading = _initial_heading(lat, lon, join_lat, join_lon)
        stamp = _time2txt(spawn)
        lines += [
            f'# {acid} ({actype}): 45 degree entry, spawn at {spawn:g} s',
            f'{stamp}>CRE {acid},{actype},{lat:.5f},{lon:.5f},{heading:.1f},'
            f'{geometry.pattern_alt_ft:.0f},{cfg.PATTERN_SPEED_KT:.0f}',
            f'{stamp}>ALT {acid},{geometry.pattern_alt_ft:.0f}',
            f'{stamp}>SPD {acid},{cfg.PATTERN_SPEED_KT:.0f}',
        ]

    thr_lat, thr_lon = geometry.thr_lat, geometry.thr_lon
    for acid, actype, spawn, distance in PATTERN_STRAIGHT_IN:
        lat, lon = geometry.latlon(geometry.u * (-distance))
        altitude = min(geometry.pattern_alt_ft,
                       distance * cfg.APPROACH_GLIDE_FT_PER_NM)
        stamp = _time2txt(spawn)
        lines += [
            f'# {acid} ({actype}): straight-in, {distance:g} nm final',
            f'{stamp}>CRE {acid},{actype},{lat:.5f},{lon:.5f},'
            f'{geometry.heading:.1f},{altitude:.0f},{cfg.PATTERN_FINAL_SPEED_KT:.0f}',
            f'{stamp}>ALT {acid},{altitude:.0f}',
            f'{stamp}>SPD {acid},{cfg.PATTERN_FINAL_SPEED_KT:.0f}',
        ]
    stamp = _time2txt(VIEW_TIME)
    lines += [
        f'{stamp}>PAN {thr_lat:.5f},{thr_lon:.5f}',
        f'{stamp}>ZOOM 6',
        f'{stamp}>SWRAD APT 2',
        f'{stamp}>ECHO SkyNexius: {len(PATTERN_FLIGHTS)} aircraft in the '
        f'{airport} pattern, runway {runway}',
    ]

    outdir = Path(output_dir) if output_dir is not None else DEFAULT_OUTPUT_DIR
    outdir.mkdir(parents=True, exist_ok=True)
    path = outdir / 'skynexius_pattern.scn'
    path.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    return path
