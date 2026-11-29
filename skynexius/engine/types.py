"""Frozen data records crossing the engine boundary.

Every field carries its unit in the name, because mixing knots, feet, nautical
miles and seconds is the most likely source of a silent error in this project:

    lat_deg, lon_deg      degrees WGS-84
    alt_ft                feet above mean sea level
    gs_kt                 ground speed, knots
    trk_deg               track over ground, degrees true (0..360)
    vs_fpm                vertical speed, feet per minute
    *_nm                  nautical miles
    *_s                   seconds
    *_kt                  knots
    *_sigma_*             one standard deviation of the same unit

The engine receives only :class:`Observation` records. Landing truth for
scoring is derived elsewhere (see :mod:`skynexius.engine.metrics`) and never
enters this stream.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

#: Where an observation came from. ``RADIO`` carries a leg name, not a position;
#: ``ADSB``/``REPLAY``/``SIM`` carry a measured position.
SourceKind = Literal['ADSB', 'RADIO', 'SIM', 'REPLAY']

ADSB = 'ADSB'
RADIO = 'RADIO'
SIM = 'SIM'
REPLAY = 'REPLAY'

#: Pattern legs, plus the two states a track can be in without a pattern leg.
ENTRY = 'ENTRY'
DOWNWIND = 'DOWNWIND'
BASE = 'BASE'
FINAL = 'FINAL'
DEPARTURE = 'DEPARTURE'
UNKNOWN = 'UNKNOWN'
LEGS = (ENTRY, DOWNWIND, BASE, FINAL, DEPARTURE, UNKNOWN)

#: Legs that hold airborne traffic inside the pattern.
PATTERN_LEGS = (ENTRY, DOWNWIND, BASE, FINAL)

#: Alert severities, in ascending order.
INFO = 'info'
CAUTION = 'caution'
WARNING = 'warning'
SEVERITIES = (INFO, CAUTION, WARNING)
SEVERITY_RANK = {INFO: 1, CAUTION: 2, WARNING: 3}


@dataclass(frozen=True)
class Observation:
    """One measurement the engine is allowed to see.

    A radio call is an observation with ``leg_call`` set and ``source=RADIO``;
    its position is unknown and the fusion stage turns it into a ghost track.
    """

    track_id: str
    received_at_s: float
    source: SourceKind
    lat_deg: float
    lon_deg: float
    alt_ft: float = 0.0
    gs_kt: float = 0.0
    trk_deg: float = 0.0
    vs_fpm: float = 0.0
    callsign: str = ''
    leg_call: str | None = None
    sigma_nm: float = 0.05
    on_ground: bool = False

    def __post_init__(self) -> None:
        if self.leg_call is not None:
            object.__setattr__(self, 'leg_call', self.leg_call.upper())
        if not self.callsign:
            object.__setattr__(self, 'callsign', self.track_id)


@dataclass(frozen=True)
class Track:
    """A fused track: measured ADS-B traffic or a radio-only ghost."""

    track_id: str
    callsign: str
    is_ghost: bool
    lat_deg: float
    lon_deg: float
    alt_ft: float
    gs_kt: float
    trk_deg: float
    vs_fpm: float
    sigma_nm: float
    first_seen_s: float
    last_seen_s: float
    leg: str = UNKNOWN
    leg_confidence: float = 0.0
    leg_hint: str | None = None
    eta_s: float | None = None
    eta_sigma_s: float | None = None
    on_ground: bool = False


@dataclass(frozen=True)
class OrderEntry:
    """One aircraft in the predicted landing order."""

    rank: int
    track_id: str
    callsign: str
    eta_s: float
    eta_sigma_s: float
    #: Probability that this aircraft lands exactly at ``rank``.
    confidence: float


@dataclass(frozen=True)
class PairConfidence:
    """Probability that ``a`` lands before ``b``."""

    a: str
    b: str
    p_a_before_b: float


@dataclass(frozen=True)
class Breakdown:
    """A predicted breakdown of the landing order.

    ``breakdown_id`` is stable for the same (kind, aircraft) so the UI can
    acknowledge or snooze an alert without it reappearing with a new identity.
    """

    breakdown_id: str
    kind: str
    severity: str
    aircraft: tuple[str, ...]
    t_s: float
    gap_s: float | None = None
    probability: float | None = None
    explanation: str = ''
    #: Leg the pilot reported on the radio, for the "said vs. happening" alert.
    hint: str | None = None
    #: Leg the track geometry shows, for the same alert.
    observed_leg: str | None = None


@dataclass(frozen=True)
class Advisory:
    """One advisory line, built from a fixed template."""

    advisory_id: str
    kind: str
    aircraft: str
    text: str
    severity: str
    t_s: float
    template: str = ''


@dataclass(frozen=True)
class Snapshot:
    """Everything the UI needs for one engine update."""

    t_s: float
    tracks: tuple[Track, ...] = ()
    order: tuple[OrderEntry, ...] = ()
    pairs: tuple[PairConfidence, ...] = ()
    breakdowns: tuple[Breakdown, ...] = ()
    advisories: tuple[Advisory, ...] = ()
    landings: tuple[tuple[str, float], ...] = ()
    runway_free_at_s: float = 0.0
    counters: dict[str, int] = field(default_factory=dict)

    def order_ids(self) -> tuple[str, ...]:
        """Callsigns in predicted landing order."""
        return tuple(entry.callsign for entry in self.order)

    @classmethod
    def from_dict(cls, data: dict) -> 'Snapshot':
        """Rebuild a snapshot from the JSON written by :meth:`to_dict`.

        Used by the stored-frame replay (and later the phone API): only fields
        present in the payload are read, so older rows stay readable.
        """
        def track(item: dict) -> Track:
            return Track(
                track_id=str(item.get('track_id', '')),
                callsign=str(item.get('callsign', '')),
                is_ghost=bool(item.get('is_ghost', False)),
                lat_deg=float(item.get('lat_deg', 0.0)),
                lon_deg=float(item.get('lon_deg', 0.0)),
                alt_ft=float(item.get('alt_ft', 0.0)),
                gs_kt=float(item.get('gs_kt', 0.0)),
                trk_deg=float(item.get('trk_deg', 0.0)),
                vs_fpm=float(item.get('vs_fpm', 0.0)),
                sigma_nm=float(item.get('sigma_nm', 0.0)),
                first_seen_s=0.0, last_seen_s=0.0,
                leg=str(item.get('leg', UNKNOWN)),
                leg_confidence=float(item.get('leg_confidence', 0.0)),
                leg_hint=item.get('leg_hint'),
                eta_s=(None if item.get('eta_s') is None
                       else float(item['eta_s'])),
                eta_sigma_s=(None if item.get('eta_sigma_s') is None
                             else float(item['eta_sigma_s'])),
                on_ground=bool(item.get('on_ground', False)))

        return cls(
            t_s=float(data.get('t_s', 0.0)),
            tracks=tuple(track(item) for item in data.get('tracks', [])),
            order=tuple(OrderEntry(
                rank=int(item.get('rank', 0)),
                track_id=str(item.get('track_id', '')),
                callsign=str(item.get('callsign', '')),
                eta_s=float(item.get('eta_s', 0.0)),
                eta_sigma_s=float(item.get('eta_sigma_s', 0.0)),
                confidence=float(item.get('confidence', 0.0)))
                for item in data.get('order', [])),
            pairs=tuple(PairConfidence(
                a=str(item.get('a', '')), b=str(item.get('b', '')),
                p_a_before_b=float(item.get('p_a_before_b', 0.0)))
                for item in data.get('pairs', [])),
            breakdowns=tuple(Breakdown(
                breakdown_id=str(item.get('breakdown_id', '')),
                kind=str(item.get('kind', '')),
                severity=str(item.get('severity', INFO)),
                aircraft=tuple(item.get('aircraft', [])),
                t_s=float(item.get('t_s', 0.0)),
                gap_s=(None if item.get('gap_s') is None
                       else float(item['gap_s'])),
                probability=(None if item.get('probability') is None
                             else float(item['probability'])),
                explanation=str(item.get('explanation', '')),
                hint=item.get('hint'),
                observed_leg=item.get('observed_leg'))
                for item in data.get('breakdowns', [])),
            advisories=tuple(Advisory(
                advisory_id=str(item.get('advisory_id', '')),
                kind=str(item.get('kind', '')),
                aircraft=str(item.get('aircraft', '')),
                text=str(item.get('text', '')),
                severity=str(item.get('severity', INFO)),
                t_s=float(item.get('t_s', 0.0)),
                template=str(item.get('template', '')))
                for item in data.get('advisories', [])),
            landings=tuple((str(item[0]), float(item[1]))
                           for item in data.get('landings', [])),
            runway_free_at_s=float(data.get('runway_free_at_s', 0.0)),
            counters=dict(data.get('counters', {})))

    def to_dict(self) -> dict:
        """JSON-serialisable form (SQLite, the phone API, the UI tables)."""
        return {
            't_s': round(self.t_s, 2),
            'runway_free_at_s': round(self.runway_free_at_s, 2),
            'counters': dict(self.counters),
            'tracks': [
                {'track_id': t.track_id, 'callsign': t.callsign,
                 'is_ghost': t.is_ghost, 'lat_deg': round(t.lat_deg, 6),
                 'lon_deg': round(t.lon_deg, 6), 'alt_ft': round(t.alt_ft, 0),
                 'gs_kt': round(t.gs_kt, 1), 'trk_deg': round(t.trk_deg, 1),
                 'vs_fpm': round(t.vs_fpm, 0), 'sigma_nm': round(t.sigma_nm, 3),
                 'leg': t.leg, 'leg_confidence': round(t.leg_confidence, 2),
                 'leg_hint': t.leg_hint,
                 'eta_s': None if t.eta_s is None else round(t.eta_s, 1),
                 'eta_sigma_s': (None if t.eta_sigma_s is None
                                 else round(t.eta_sigma_s, 1)),
                 'on_ground': t.on_ground}
                for t in self.tracks],
            'order': [
                {'rank': e.rank, 'track_id': e.track_id,
                 'callsign': e.callsign, 'eta_s': round(e.eta_s, 1),
                 'eta_sigma_s': round(e.eta_sigma_s, 1),
                 'confidence': round(e.confidence, 3)}
                for e in self.order],
            'pairs': [
                {'a': p.a, 'b': p.b, 'p_a_before_b': round(p.p_a_before_b, 3)}
                for p in self.pairs],
            'breakdowns': [
                {'breakdown_id': b.breakdown_id, 'kind': b.kind,
                 'severity': b.severity, 'aircraft': list(b.aircraft),
                 't_s': round(b.t_s, 2),
                 'gap_s': None if b.gap_s is None else round(b.gap_s, 1),
                 'probability': (None if b.probability is None
                                 else round(b.probability, 3)),
                 'hint': b.hint, 'observed_leg': b.observed_leg,
                 'explanation': b.explanation}
                for b in self.breakdowns],
            'advisories': [
                {'advisory_id': a.advisory_id, 'kind': a.kind,
                 'aircraft': a.aircraft, 'text': a.text,
                 'severity': a.severity, 't_s': round(a.t_s, 2),
                 'template': a.template}
                for a in self.advisories],
            'landings': [[callsign, round(t, 2)] for callsign, t in self.landings],
        }
