"""Shared configuration for the SkyNexius simulation layers and the portal.

Everything in this module is plain data and math: it is imported both inside
BlueSky's simulation node (through the plugins) and by the PyQt6 portal, which
runs in a separate process.
"""

from __future__ import annotations

import math
from pathlib import Path

#: Working directory of this version of the project: the folder that holds
#: ``settings.cfg``, ``plugins/``, ``portal/`` and ``scenario/``.
PROJECT_ROOT = Path(__file__).resolve().parents[1]

# --- Airports ---------------------------------------------------------------

#: Airport used when ``settings.cfg`` does not specify one.
DEFAULT_AIRPORT = 'N57'

#: Airports this project knows without the BlueSky navigation database.
#:
#: The database only ships large airports, so small fields such as N57 are
#: described here with their real data (threshold positions, true runway
#: headings, elevation and radio frequencies). ``threshold`` may be ``None``,
#: in which case the airport reference point is used.
AIRPORT_DB = {
    'N57': {
        'name': 'New Garden Airport, Toughkenamon PA',
        'lat': 39.8305125,
        'lon': -75.7697536,
        'elevation_ft': 435.2,
        'arrival_runway': '24',
        # CTAF/UNICOM 123.05; N57 has no control tower, ground or ATIS.
        'frequencies': {'CTAF': '123.050'},
        'runways': {
            '06': {'heading': 46.0, 'threshold': (39.826974, -75.774461),
                   'length_ft': 3693},
            '24': {'heading': 226.0, 'threshold': (39.834051, -75.765046),
                   'length_ft': 3693},
        },
    },
    'KPHL': {
        'name': 'Philadelphia International',
        'lat': 39.872,
        'lon': -75.241,
        'elevation_ft': 36.0,
        'arrival_runway': '27R',
        'frequencies': {'ATIS': '133.400', 'GND': '121.900',
                        'TWR': '118.500', 'CTAF': '122.800'},
        'runways': {
            '09L': {'heading': 76.0, 'threshold': None, 'length_ft': 9500},
            '27R': {'heading': 256.0, 'threshold': None, 'length_ft': 9500},
            '09R': {'heading': 76.0, 'threshold': None, 'length_ft': 10500},
            '27L': {'heading': 256.0, 'threshold': None, 'length_ft': 10500},
            '17': {'heading': 167.0, 'threshold': None, 'length_ft': 6500},
            '35': {'heading': 347.0, 'threshold': None, 'length_ft': 6500},
        },
    },
}


def airport() -> str:
    """Airport of this run: ``airport`` in settings.cfg, else the default."""
    try:
        import bluesky as bs
        name = getattr(bs.settings, 'airport', None)
    except Exception:
        name = None
    return str(name or DEFAULT_AIRPORT).upper()


def _current_airport() -> str:
    """Configured airport; helper so parameter names cannot shadow it."""
    return airport()


def airport_info(name: str | None = None) -> dict:
    """Description of an airport (name, position, runways, frequencies)."""
    key = (name or airport()).upper()
    info = AIRPORT_DB.get(key)
    if info is not None:
        return info
    # An airport that only the navigation database knows: describe it generically
    return {'name': key, 'lat': None, 'lon': None, 'elevation_ft': 0.0,
            'arrival_runway': None, 'frequencies': {'CTAF': '122.800'},
            'runways': {}}


def _navdb_runways(name: str) -> dict[str, float]:
    """Runway headings from the BlueSky navigation database, if available."""
    try:
        import bluesky as bs
        thresholds = bs.navdb.rwythresholds.get(name, {}) if bs.navdb else {}
    except Exception:
        thresholds = {}
    return {key: float(value[2]) for key, value in thresholds.items()}


def runways(name: str | None = None) -> dict[str, float]:
    """Runway designator -> true heading for an airport."""
    key = (name or airport()).upper()
    info = AIRPORT_DB.get(key, {})
    table = {designator: float(data.get('heading', 0.0))
             for designator, data in info.get('runways', {}).items()}
    return table or _navdb_runways(key)


def frequencies(name: str | None = None) -> dict[str, str]:
    """Radio channel -> frequency [MHz] for an airport."""
    return dict(airport_info(name).get('frequencies', {}))


def default_runway(name: str | None = None) -> str:
    """Preferred arrival runway of an airport (weather may change it)."""
    info = airport_info(name)
    runway = info.get('arrival_runway')
    if runway:
        return str(runway)
    available = runways(name)
    return next(iter(available)) if available else '27'


#: Backwards-compatible constants for the configured airport.
AIRPORT = DEFAULT_AIRPORT
AIRPORT_NAME = AIRPORT_DB[DEFAULT_AIRPORT]['name']
RUNWAYS = runways(DEFAULT_AIRPORT)
FREQUENCIES = frequencies(DEFAULT_AIRPORT)

# --- Arrival sequencing and approach control -------------------------------

#: Default arrival runway of the configured airport (the weather layer may pick
#: another one). Use :func:`default_runway` for the airport of this run.
RUNWAY = default_runway(DEFAULT_AIRPORT)

#: Aircraft closer than this to the runway threshold join the sequencing queue [nm].
SEQUENCING_RADIUS_NM = 35.0

#: Only airborne aircraft take part in the arrival sequence: anything slower or
#: lower than these values is considered to be on the ground (taxiing).
MIN_SEQUENCING_ALT_FT = 1500.0
MIN_SEQUENCING_SPEED_KT = 80.0

#: A landing is recorded inside this radius from the threshold [nm] ...
LANDING_RADIUS_NM = 0.25

#: ... and below this height above the threshold [ft].
LANDING_HEIGHT_FT = 400.0

#: Speed window used to absorb delay on the approach [kt CAS].
MIN_APPROACH_SPEED_KT = 150.0
MAX_APPROACH_SPEED_KT = 260.0

#: Delay above which an arrival is put into a hold instead of being slowed [s].
HOLD_ENTER_DELAY_S = 90.0

#: An arrival is also held when the speed needed to make its slot drops below
#: the minimum approach speed, as long as it is still this far out [nm].
HOLD_MIN_DISTANCE_NM = 3.0

#: A holding arrival is released back into the approach when its delay drops
#: below this value (hysteresis prevents hold/approach chattering) [s].
HOLD_EXIT_DELAY_S = 30.0

#: Holding pattern: heading increment per step and the step interval [s].
HOLD_TURN_DEG = 30.0
HOLD_TURN_INTERVAL_S = 12.0

#: Speed flown while holding [kt CAS].
HOLD_SPEED_KT = 180.0

#: Nominal 3 degree approach path [ft per nm].
APPROACH_GLIDE_FT_PER_NM = 318.0

#: Lowest height commanded on the approach path [ft].
APPROACH_MIN_HEIGHT_FT = 50.0

# --- Sequencing algorithm selection ----------------------------------------

#: Which sequencing implementation the layer runs: 'FCFS' or 'RULES'.
SEQUENCING_ALGORITHM = 'FCFS'

# --- Rule-based sequencing (pilot-style IF-THEN rules) ---------------------

#: Inside this distance, an aircraft that is far too early for its slot has to
#: break off the approach [nm].
RULE_GO_AROUND_NM = 2.0

#: ... where "far too early" means arriving more than this before the slot [s].
RULE_GO_AROUND_EARLY_S = 15.0

#: An aircraft that went around may re-enter the sequence after this time [s].
RULE_GO_AROUND_REENTRY_S = 90.0

#: Fairness cap: an aircraft waiting longer than this is promoted [s].
RULE_MAX_DELAY_S = 900.0

#: On final, the aircraft flies the stabilised approach speed from this
#: distance onwards [nm].
RULE_FINAL_NM = 4.0

#: A follower whose ETA is closer than (leader slot - gap) would overtake; it
#: is slowed down instead [s].
RULE_OVERTAKE_MARGIN_S = 5.0

# --- SkyNexius advisories (condition B of the experiment) -------------------

#: Whether the advisories are given to the pilots by default.
ADVISOR_ENABLED = False

#: An advisory warns this many seconds before the required spacing is violated.
ADVISOR_WARN_MARGIN_S = 15.0

# --- Operating modes (staff / pilot / automated advisory) -------------------

#: The operating modes the portal can select. The mode drives the simulation:
#: STAFF leaves the pilots to themselves (no advisories, no automated UNICOM),
#: PILOT switches the SkyNexius advisories on for the pilots, and ADVISORY adds
#: the automated UNICOM that answers a single request on the CTAF.
MODE_STAFF = 'STAFF'
MODE_PILOT = 'PILOT'
MODE_ADVISORY = 'ADVISORY'
MODES = (MODE_STAFF, MODE_PILOT, MODE_ADVISORY)

#: Operating mode at startup (the portal changes it with the ``MODE`` command).
OPERATING_MODE = MODE_STAFF

# --- Automated UNICOM advisory (47 CFR 87.219 / 87.213(c)) ------------------

#: Whether the automated UNICOM answers a request on the CTAF. Switched on by
#: the ADVISORY operating mode; never on in STAFF or PILOT mode.
UNICOM_ENABLED = False

#: A single automated broadcast must stay well under one minute (87.219).
UNICOM_MAX_SECONDS = 60.0

#: ... and be brief: this is the hard word limit for one broadcast.
UNICOM_MAX_WORDS = 100

#: Estimated radio speech rate used to check the duration of a broadcast
#: [words per second] (about 150 words per minute, a normal CTAF pace).
UNICOM_WORDS_PER_SECOND = 2.5

#: One automated reply per this interval at most: the frequency is shared.
UNICOM_RATE_LIMIT_S = 60.0

#: Aircraft reported in one automated broadcast at most.
UNICOM_MAX_TRAFFIC = 4

# --- Real ADS-B traffic (OpenSky Network) ----------------------------------

#: Aircraft seen by ADS-B closer than this to the airport are turned into
#: arrivals for the sequencing experiment [nm].
ADSB_SEED_RADIUS_NM = 10.0

#: Only aircraft of the field itself are used: a US registration callsign
#: (``N...``) and, relative to the field elevation, within this height band and
#: above this speed [ft AGL, kt]. Airliners inbound to a nearby hub are excluded.
ADSB_LOCAL_ONLY = True
ADSB_MIN_ALT_FT = 300.0
ADSB_MAX_ALT_AGL_FT = 3000.0
ADSB_MIN_SPEED_KT = 60.0

#: Aircraft type used for ADS-B contacts (the feed carries no type information).
ADSB_DEFAULT_TYPE = 'C172'

# --- VFR traffic pattern (non-towered field, pilots sequence themselves) ----

#: Pattern altitude above the field elevation [ft] (AC 90-66C).
PATTERN_ALTITUDE_AGL_FT = 1000.0

#: Lateral distance of the downwind leg from the runway centreline [nm].
PATTERN_OFFSET_NM = 0.9

#: How far the downwind leg extends beyond the threshold [nm].
PATTERN_DOWNWIND_NM = 1.4

#: Final approach length, from the base turn to the threshold [nm]
#: (a real pattern turns base about half a mile to a mile out).
PATTERN_FINAL_NM = 0.8

#: Pattern speeds. Real C172 values (Cessna 172S POH): approach 65-70 KIAS,
#: downwind 85-95 KIAS, max flap extension 85 KIAS, stall (Vso) 40 KCAS.
#: BlueSky's performance data has no light aircraft, so the envelope is capped
#: by hand in the plugin (see PATTERN_ENVELOPE).
PATTERN_SPEED_KT = 90.0          # downwind / base
PATTERN_FINAL_SPEED_KT = 70.0    # final approach
PATTERN_SLOW_SPEED_KT = 65.0     # following traffic ahead

#: Speed envelope imposed on pattern aircraft [kt] (light-aircraft limits).
PATTERN_ENVELOPE_KT = (55.0, 140.0)

#: Speed factor per aircraft type in the pattern: a faster aircraft flies the
#: same circuit quicker. (OpenAP has no Bonanza/Cirrus; an E190 with a factor is
#: used as the "faster traffic" stand-in and capped to light-aircraft speeds.)
PATTERN_SPEED_SCALE = {'C172': 1.0, 'E190': 1.35}

#: Time the runway is blocked after a touchdown (rollout and vacate) [s].
PATTERN_RUNWAY_OCCUPANCY_S = 35.0

#: Minimum visual gap to the aircraft ahead on final [s].
PATTERN_MIN_FINAL_GAP_S = 60.0

#: Inside this distance on final, losing the spacing means going around [nm].
PATTERN_GO_AROUND_NM = 0.8

#: How far one "extend downwind" moves the turn point, and how long an orbit
#: (a 360 for spacing) lasts [nm, s].
PATTERN_EXTEND_NM = 0.6
PATTERN_ORBIT_S = 60.0

#: Radius of the orbit flown for spacing [nm].
PATTERN_ORBIT_RADIUS_NM = 0.4

#: Aircraft inside this radius of the field are in the pattern [nm].
PATTERN_RADIUS_NM = 6.0


def offset_to_latlon(aptlat: float, aptlon: float,
                     north_nm: float, east_nm: float) -> tuple[float, float]:
    """Convert a north/east offset in nautical miles to a lat/lon position."""
    lat = aptlat + north_nm / 60.0
    lon = aptlon + east_nm / (60.0 * math.cos(math.radians(aptlat)))
    return lat, lon


def latlon_to_offset(aptlat: float, aptlon: float,
                     lat: float, lon: float) -> tuple[float, float]:
    """Convert a lat/lon position to a north/east offset in nautical miles."""
    north_nm = (lat - aptlat) * 60.0
    east_nm = (lon - aptlon) * 60.0 * math.cos(math.radians(aptlat))
    return north_nm, east_nm


def airport_position(navdb, airport: str | None = None) -> tuple[float, float]:
    """Return the (lat, lon) of an airport.

    The navigation database is used when it knows the airport; otherwise the
    position stored in :data:`AIRPORT_DB` is used (small fields).
    """
    key = (airport or _current_airport()).upper()
    if navdb is not None:
        idx = navdb.getaptidx(key)
        if idx >= 0:
            return float(navdb.aptlat[idx]), float(navdb.aptlon[idx])
    info = AIRPORT_DB.get(key)
    if info is not None and info.get('lat') is not None:
        return float(info['lat']), float(info['lon'])
    raise ValueError(f'Airport {key} is not in the navigation database nor in '
                     f'the project airport table')


def runway_threshold(navdb, airport: str | None = None,
                     runway: str | None = None) -> tuple[float, float, float]:
    """Return (lat, lon, heading) of a runway threshold.

    Order of preference: the navigation database, then the real threshold of the
    project airport table, then the airport reference point with the runway
    heading from the table.
    """
    key = (airport or _current_airport()).upper()
    info = AIRPORT_DB.get(key, {})
    table = info.get('runways', {})
    designator = runway or info.get('arrival_runway') or (
        next(iter(table)) if table else None)

    if navdb is not None:
        thresholds = navdb.rwythresholds.get(key, {})
        for candidate in (designator, (designator or '').lstrip('0'),
                          (designator or '').zfill(3)):
            if candidate and candidate in thresholds:
                lat, lon, heading = thresholds[candidate]
                return float(lat), float(lon), float(heading)

    if designator and designator in table:
        data = table[designator]
        threshold = data.get('threshold')
        lat, lon = threshold if threshold else airport_position(navdb, key)
        return float(lat), float(lon), float(data.get('heading', 0.0))

    raise ValueError(f'Runway {designator} of {key} is not known: neither the '
                     f'navigation database nor the project airport table has it')
