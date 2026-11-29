"""Trajectory replay: TrajAir CSV files and the project's recorded traces.

The loader is deliberately tolerant about column names (TrajAir, the project's
own trace format and OpenSky dumps all differ) but never invents a value: a
missing required column raises, and an unparsable row is skipped, not zeroed.

The replay converts rows into :class:`Observation` records. Two separations are
important:

* the *observed landing order* used for scoring is derived by
  :func:`skynexius.engine.metrics.landing_events` from the samples, **after**
  the run - it is never part of the observation stream;
* rows are downsampled to at most one observation per aircraft per
  ``sample_interval_s`` so the engine sees a realistic 1 Hz feed, not a dense
  research dataset.
"""

from __future__ import annotations

import csv
import hashlib
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Sequence

from ..engine import config as cfg
from ..engine import geo
from ..engine.source import SourceMeta
from ..engine.types import REPLAY, Observation

#: Column aliases accepted when reading a trajectory file.
ALIASES = {
    'time_s': ('time_s', 'time', 'timestamp', 'Time', 'epoch', 'seconds'),
    'callsign': ('callsign', 'Callsign', 'icao24', 'aircraft', 'Aircraft'),
    'lat': ('lat', 'latitude', 'Latitude', 'Lat', 'lat_deg'),
    'lon': ('lon', 'longitude', 'Longitude', 'Lon', 'lng', 'lon_deg'),
    'alt_ft': ('alt_ft', 'alt', 'altitude', 'Altitude', 'baroaltitude',
               'geoaltitude'),
    'gs_kt': ('gs_kt', 'groundspeed', 'velocity', 'spd', 'speed'),
    'trk_deg': ('trk_deg', 'track', 'heading', 'trk'),
    'on_ground': ('on_ground', 'onground', 'OnGround', 'ground'),
}

#: Required columns: without them a row is meaningless.
REQUIRED = ('time_s', 'callsign', 'lat', 'lon')

#: Columns of the published TrajAir raw ADS-B day files (``<MM-DD-YY>_adsb``).
#: The layout differs from the project's own trace format in three ways that
#: matter: the timestamp is split over ``Date`` and ``Time``, the callsign is
#: ``Tail`` and ``Altitude`` is height above the field, not feet MSL.
TRAJAIR_RAW_COLUMNS = ('ID', 'Time', 'Date', 'Altitude', 'Speed', 'Heading',
                       'Lat', 'Lon', 'Age', 'Range', 'Bearing', 'Tail', 'Metar')

#: The four columns that identify a raw TrajAir day file.
RAW_SIGNATURE = ('Date', 'Time', 'Tail', 'Altitude')

#: Height above the field at which an aircraft counts as airborne in a raw day
#: file [ft AGL]. Below it the feed cannot tell a parked aircraft from one that
#: has just touched down.
RAW_AIRBORNE_AGL_FT = 300.0

#: Radius around the active threshold inside which a raw contact may be read as
#: a landing [nm]. Covers the runway and the touchdown zone; the runway itself is
#: 0.79 nm long, so nothing past the far end is ever needed.
RAW_CONTACT_RADIUS_NM = 1.0

#: Ground speed at or below which a contact inside that radius may be read as
#: being on the ground [kt]. Final approach is flown at 60-70 kt and the rollout
#: runs 35-50 kt in this feed, so this threshold sits between the two.
RAW_CONTACT_SPEED_KT = 55.0

#: Ground speed at or above which a contact is released back to "airborne" [kt].
RAW_RELEASE_SPEED_KT = 75.0

#: Height above the field above which a contact is released back to "airborne"
#: even if its speed is still low [ft AGL].
RAW_RELEASE_AGL_FT = 1500.0

#: Climb rate above which a contact is treated as departing, not landing
#: [ft/min]. A departure and a landed aircraft both sit near the threshold at
#: 45-55 kt, and the feed freezes altitude on touchdown, so the vertical trend
#: is the only signal that separates them.
RAW_CLIMB_FPM = 200.0

#: Look-back window over which the vertical trend is measured [s].
RAW_TREND_WINDOW_S = 20.0


@dataclass(frozen=True)
class Sample:
    """One trajectory sample."""

    time_s: float
    callsign: str
    lat: float
    lon: float
    alt_ft: float
    gs_kt: float
    trk_deg: float
    on_ground: bool


def _pick(row: dict, field: str) -> str | None:
    for name in ALIASES[field]:
        if name in row and row[name] not in ('', None):
            return row[name]
    return None


def file_hash(path: str | Path) -> str:
    """SHA-256 of a dataset file, saved with every run that used it."""
    digest = hashlib.sha256()
    with Path(path).open('rb') as handle:
        for chunk in iter(lambda: handle.read(65536), b''):
            digest.update(chunk)
    return digest.hexdigest()[:16]


def is_raw_trajair(fieldnames: Sequence[str] | None) -> bool:
    """True when a header is the published TrajAir raw ADS-B layout."""
    if not fieldnames:
        return False
    names = {str(name).strip() for name in fieldnames}
    return all(column in names for column in RAW_SIGNATURE)


def _raw_timestamp(date_text: str, time_text: str) -> datetime | None:
    """Parse TrajAir's separate ``Date`` and ``Time`` columns, or return None."""
    stamp = f'{(date_text or "").strip()} {(time_text or "").strip()}'.strip()
    if not stamp:
        return None
    for pattern in ('%m/%d/%Y %H:%M:%S.%f', '%m/%d/%Y %H:%M:%S'):
        try:
            return datetime.strptime(stamp, pattern)
        except ValueError:
            continue
    return None


def _number(text: str | None) -> float:
    """Parse a feed cell, treating an empty cell as zero (never as a guess)."""
    try:
        return float(str(text).strip())
    except (TypeError, ValueError):
        return 0.0


def _climb_fpm(rows: list[Sample], index: int) -> float:
    """Vertical trend at ``rows[index]`` over the look-back window [ft/min].

    The oldest row inside the window is used, so the trend spans as much of the
    window as the feed allows. ``0.0`` means "no evidence either way".
    """
    row = rows[index]
    for back in range(index - 1, -1, -1):
        earlier = rows[back]
        span = row.time_s - earlier.time_s
        if span > RAW_TREND_WINDOW_S:
            break
        if span > 0.0:
            return (row.alt_ft - earlier.alt_ft) / span * 60.0
    return 0.0


def _mark_ground_contacts(samples: list[Sample],
                          airport: cfg.AirportSpec) -> None:
    """Flag on-ground rows in place and drop aircraft that never fly.

    The published feed carries no on-ground flag, so it is inferred from the
    behaviour the feed does report:

    * a contact inside 1 nm of the active threshold at 55 kt or less that is not
      climbing is on the ground; it stays on the ground until it rolls at 75 kt
      or climbs above 1500 ft AGL, so a rollout and its taxi are one contact,
      not many;
    * aircraft that never climb above 300 ft AGL are parked or taxiing only and
      are not traffic, so they are dropped;
    * each aircraft's rows before its first climb are dropped too, so a
      departure's taxi is never read as a landing.

    Two feed quirks make the extra conditions necessary. Landed aircraft keep
    transmitting their last airborne altitude for a while (the feed freezes it),
    so height alone cannot prove a touchdown - hence the speed and radius test.
    A departure leaving the threshold is also slow and close, so the vertical
    trend is checked as well: a climbing contact is leaving, not arriving.
    """
    by_callsign: dict[str, list[Sample]] = {}
    for sample in samples:
        by_callsign.setdefault(sample.callsign, []).append(sample)
    kept: list[Sample] = []
    for rows in by_callsign.values():
        first_airborne = next(
            (index for index, row in enumerate(rows)
             if row.alt_ft - airport.elevation_ft >= RAW_AIRBORNE_AGL_FT), None)
        if first_airborne is None:
            continue                       # never left the ground: not traffic
        on_ground = False
        for index in range(first_airborne, len(rows)):
            row = rows[index]
            agl = row.alt_ft - airport.elevation_ft
            near = geo.distance_nm(
                row.lat, row.lon, airport.threshold_lat_deg,
                airport.threshold_lon_deg) <= RAW_CONTACT_RADIUS_NM
            if on_ground:
                if row.gs_kt >= RAW_RELEASE_SPEED_KT or agl > RAW_RELEASE_AGL_FT:
                    on_ground = False
            elif (near and row.gs_kt <= RAW_CONTACT_SPEED_KT
                  and _climb_fpm(rows, index) <= RAW_CLIMB_FPM):
                on_ground = True
            kept.append(Sample(row.time_s, row.callsign, row.lat, row.lon,
                               row.alt_ft, row.gs_kt, row.trk_deg, on_ground))
    kept.sort(key=lambda item: item.time_s)
    samples[:] = kept


def _load_raw_trajair(path: str | Path,
                      airport: cfg.AirportSpec) -> list[Sample]:
    """Read a published TrajAir raw ADS-B day file into :class:`Sample` records.

    Documented transformations, none of which invents a value:

    * ``Date`` + ``Time`` become seconds since the first row. The day files
      cross midnight, so the date column cannot be ignored;
    * ``Tail`` becomes the callsign;
    * ``Altitude`` is height above the field, so the airport's surveyed
      elevation is added to report feet MSL. In the 2020-09-18 file the pattern
      sits at 1000-1200 ft and parked traffic at 0 ft in that column;
    * ``Speed`` becomes ground speed and ``Heading`` the track over ground; an
      empty cell is left as zero so the replay derives the track from the next
      position instead of trusting a placeholder;
    * rows repeated with the same timestamp and position are collapsed.

    Ground contacts are inferred afterwards by :func:`_mark_ground_contacts`.
    """
    rows: list[tuple[datetime, Sample]] = []
    seen: set[tuple] = set()
    with Path(path).open('r', newline='', encoding='utf-8-sig') as handle:
        for row in csv.DictReader(handle):
            stamp = _raw_timestamp(row.get('Date', ''), row.get('Time', ''))
            callsign = str(row.get('Tail') or '').strip()
            if stamp is None or not callsign:
                continue
            try:
                lat = float(str(row.get('Lat') or '').strip())
                lon = float(str(row.get('Lon') or '').strip())
            except (TypeError, ValueError):
                continue
            key = (stamp, callsign, round(lat, 7), round(lon, 7),
                   round(_number(row.get('Altitude')), 1))
            if key in seen:
                continue
            seen.add(key)
            rows.append((stamp, Sample(
                0.0, callsign, lat, lon,
                _number(row.get('Altitude')) + airport.elevation_ft,
                _number(row.get('Speed')), _number(row.get('Heading')), False)))
    if not rows:
        raise ValueError(f'no usable trajectory rows in {path}')
    rows.sort(key=lambda item: item[0])
    origin = rows[0][0]
    samples = [Sample((stamp - origin).total_seconds(), row.callsign, row.lat,
                      row.lon, row.alt_ft, row.gs_kt, row.trk_deg, row.on_ground)
               for stamp, row in rows]
    _mark_ground_contacts(samples, airport)
    return samples


def load_trajectories(path: str | Path,
                      airport: cfg.AirportSpec | None = None) -> list[Sample]:
    """Read a trajectory file into :class:`Sample` records.

    Two layouts are understood: the project's own trace format (the alias table
    above) and the published TrajAir raw ADS-B day files. The raw layout needs
    the airport to convert its above-field altitude to feet MSL, so ``airport``
    defaults to the configured one.
    """
    samples: list[Sample] = []
    with Path(path).open('r', newline='', encoding='utf-8-sig') as handle:
        lines = (line for line in handle if not line.lstrip().startswith('#'))
        reader = csv.DictReader(lines)
        if reader.fieldnames is None:
            raise ValueError(f'no header in {path}')
        if is_raw_trajair(reader.fieldnames):
            return _load_raw_trajair(path, airport or cfg.get_airport())
        missing = [field for field in REQUIRED
                   if not any(alias in reader.fieldnames
                              for alias in ALIASES[field])]
        if missing:
            raise ValueError(
                f'{path} is missing required column(s) {missing}; '
                f'found {reader.fieldnames}')
        for row in reader:
            try:
                time_s = float(_pick(row, 'time_s'))
                callsign = str(_pick(row, 'callsign') or '').strip()
                lat = float(_pick(row, 'lat'))
                lon = float(_pick(row, 'lon'))
            except (TypeError, ValueError):
                continue
            if not callsign:
                continue
            try:
                alt = float(_pick(row, 'alt_ft') or 0.0)
                gs = float(_pick(row, 'gs_kt') or 0.0)
                trk = float(_pick(row, 'trk_deg') or 0.0)
            except ValueError:
                alt, gs, trk = 0.0, 0.0, 0.0
            ground = str(_pick(row, 'on_ground') or '').lower()
            samples.append(Sample(time_s, callsign, lat, lon, alt, gs, trk,
                                  ground in ('1', 'true', 'yes')))
    if not samples:
        raise ValueError(f'no usable trajectory rows in {path}')
    samples.sort(key=lambda item: item.time_s)
    return samples


def _derive_tracks(samples: list[Sample]) -> dict[int, float]:
    """Track over ground per row, from the supplied column or the next position."""
    by_time: dict[str, list[Sample]] = {}
    for sample in samples:
        by_time.setdefault(sample.callsign, []).append(sample)
    tracks: dict[int, float] = {}
    for rows in by_time.values():
        for index, sample in enumerate(rows):
            forward = sample.trk_deg
            if forward == 0.0:
                for later in rows[index + 1:]:
                    if later.time_s - sample.time_s > 120.0:
                        break
                    if (later.lat != sample.lat or later.lon != sample.lon):
                        forward = geo.bearing_deg(sample.lat, sample.lon,
                                                 later.lat, later.lon)
                        break
            tracks[id(sample)] = forward
    return tracks


def _window_samples(samples: list[Sample], start_s: float | None,
                    duration_s: float | None) -> list[Sample]:
    """Clip a sample list to a window, measured from its first sample.

    The clipped samples are re-based so the first one sits at ``0.0``: the run
    and the truth both use that base, so a landing time in the truth and a
    frame time in the run mean the same instant.
    """
    if not samples or (start_s is None and duration_s is None):
        return samples
    origin = samples[0].time_s
    begin = origin + (start_s or 0.0)
    end = begin + duration_s if duration_s is not None else float('inf')
    clipped = [sample for sample in samples
               if begin <= sample.time_s <= end]
    if not clipped:
        raise ValueError(
            f'time window {start_s}..{duration_s} s selects no samples')
    base = clipped[0].time_s
    return [replace(sample, time_s=sample.time_s - base) for sample in clipped]


class TrajAirReplay:
    """A recorded trajectory file, replayed as a 1 Hz observation stream."""

    def __init__(self, path: str | Path | None = None,
                 samples: list[Sample] | None = None,
                 settings: cfg.EngineSettings | None = None,
                 airport: cfg.AirportSpec | None = None,
                 sample_interval_s: float = 1.0,
                 include_ground: bool = False,
                 start_s: float | None = None,
                 duration_s: float | None = None) -> None:
        self.settings = settings or cfg.EngineSettings()
        self.airport = airport or cfg.get_airport()
        self.path = Path(path) if path is not None else None
        self.samples = (samples if samples is not None
                        else load_trajectories(path, self.airport))
        self.samples = _window_samples(self.samples, start_s, duration_s)
        self.sample_interval_s = float(sample_interval_s)
        self.include_ground = include_ground
        self._timeline: list[tuple[float, Observation]] = []
        self._index = 0
        self._started = False
        first_s = self.samples[0].time_s
        last_s = self.samples[-1].time_s
        self.meta = SourceMeta(
            kind=REPLAY,
            name=self.path.name if self.path is not None else 'in-memory samples',
            dataset_hash=file_hash(self.path) if self.path is not None else '',
            start_s=0.0, end_s=last_s - first_s,
            path=str(self.path) if self.path is not None else '',
            notes={'samples': len(self.samples),
                   'callsigns': len({sample.callsign for sample in self.samples}),
                   'sample_interval_s': self.sample_interval_s,
                   'include_ground': self.include_ground,
                   'airport': self.airport.code,
                   'window_start_s': first_s,
                   'window_end_s': last_s})

    # ------------------------------------------------------------------
    def start(self) -> None:
        """Build the downsampled observation timeline and rewind it."""
        if self._started:
            self._index = 0
            return
        tracks = _derive_tracks(self.samples)
        start_s = self.samples[0].time_s
        last_emitted: dict[str, float] = {}
        timeline: list[tuple[float, Observation]] = []
        for sample in self.samples:
            if sample.on_ground and not self.include_ground:
                continue
            distance_nm = geo.distance_nm(
                sample.lat, sample.lon, self.airport.threshold_lat_deg,
                self.airport.threshold_lon_deg)
            if distance_nm > self.settings.track_radius_nm:
                continue
            t_rel = sample.time_s - start_s
            previous = last_emitted.get(sample.callsign)
            if (previous is not None
                    and t_rel - previous < self.sample_interval_s):
                continue
            last_emitted[sample.callsign] = t_rel
            timeline.append((t_rel, Observation(
                track_id=sample.callsign, received_at_s=t_rel,
                source=REPLAY, lat_deg=sample.lat, lon_deg=sample.lon,
                alt_ft=sample.alt_ft, gs_kt=sample.gs_kt,
                trk_deg=tracks.get(id(sample), 0.0), vs_fpm=0.0,
                callsign=sample.callsign,
                sigma_nm=self.settings.adsb_sigma_nm,
                on_ground=sample.on_ground)))
        timeline.sort(key=lambda item: item[0])
        self._timeline = timeline
        self._index = 0
        self._started = True

    def observations(self, now_s: float) -> list[Observation]:
        """Observations that arrived at or before ``now_s`` since the last call."""
        batch: list[Observation] = []
        while (self._index < len(self._timeline)
               and self._timeline[self._index][0] <= now_s + 1e-9):
            batch.append(self._timeline[self._index][1])
            self._index += 1
        return batch

    def stop(self) -> None:
        self._timeline = []
        self._index = 0
        self._started = False

    @property
    def finished(self) -> bool:
        return self._index >= len(self._timeline)

    @property
    def duration_s(self) -> float:
        return self.meta.end_s or 0.0


def truth_from_samples(samples: list[Sample], airport: cfg.AirportSpec,
                       settings: cfg.EngineSettings) -> 'TruthView':
    """Observed landing times for scoring (never seen by the engine)."""
    from ..engine.airport import PatternGeometry
    from ..engine.metrics import TruthView, landing_events
    geometry = PatternGeometry(airport, settings)
    return TruthView(landings=landing_events(samples, geometry, settings),
                     source=airport.code)
