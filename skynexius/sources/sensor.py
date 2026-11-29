"""Sensor model: what the station can actually see, not what is flying.

The simulation knows the exact position of every aircraft. A receiver does not.
This module is the boundary that removes the difference:

* only the fraction of aircraft with ADS-B Out appear as measured tracks;
* their positions carry noise and an occasional dropout;
* radio calls are occasional, may be stepped on, and some aircraft never
  transmit at all;
* a radio observation carries a **leg name and no position** - its coordinates
  are ``NaN`` on purpose, so no later stage can accidentally use truth.

All randomness comes from a seeded generator, so a simulated run is exactly
reproducible from its seed.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field

from ..engine import geo
from ..engine.types import ADSB, RADIO, Observation


@dataclass(frozen=True)
class SensorSettings:
    """Quality of the observation chain (engineering placeholders)."""

    #: Fraction of aircraft with ADS-B Out.
    adsb_fraction: float = 0.5
    #: 1-sigma position error of a measured track [nm].
    position_sigma_nm: float = 0.05
    #: Altitude / speed / track noise of a measured track [ft, kt, deg].
    altitude_sigma_ft: float = 25.0
    speed_sigma_kt: float = 2.0
    track_sigma_deg: float = 2.0
    #: Probability that one ADS-B update is missing.
    dropout_probability: float = 0.05
    #: Fraction of aircraft that never transmit on the radio.
    silent_fraction: float = 0.10
    #: Probability that an aircraft makes its leg call.
    radio_call_probability: float = 0.85
    #: Two calls closer together than this cancel each other [s].
    step_on_window_s: float = 3.0


@dataclass(frozen=True)
class TruthAircraft:
    """One aircraft as the simulation knows it (never handed to the engine)."""

    track_id: str
    callsign: str
    lat_deg: float
    lon_deg: float
    alt_ft: float
    gs_kt: float
    trk_deg: float
    vs_fpm: float
    leg: str
    on_ground: bool = False


@dataclass
class SensorModel:
    """Turns simulated truth into observations a receiver could produce."""

    settings: SensorSettings = field(default_factory=SensorSettings)
    seed: int = 0
    _rng: random.Random = field(init=False, repr=False)
    _adsb: dict[str, bool] = field(default_factory=dict, init=False)
    _silent: dict[str, bool] = field(default_factory=dict, init=False)
    _announced: dict[str, str] = field(default_factory=dict, init=False)
    _last_call_s: float = field(default=-1.0e9, init=False)
    counters: dict[str, int] = field(default_factory=lambda: {
        'position_updates': 0, 'radio_calls': 0, 'calls_lost': 0,
        'dropouts': 0, 'not_equipped': 0}, init=False)

    def __post_init__(self) -> None:
        self._rng = random.Random(self.seed)

    def reset(self) -> None:
        """Back to the initial seeded state."""
        self._rng = random.Random(self.seed)
        self._adsb.clear()
        self._silent.clear()
        self._announced.clear()
        self._last_call_s = -1.0e9
        for key in self.counters:
            self.counters[key] = 0

    def _has_adsb(self, track_id: str) -> bool:
        if track_id not in self._adsb:
            self._adsb[track_id] = self._rng.random() < self.settings.adsb_fraction
        return self._adsb[track_id]

    def _is_silent(self, track_id: str) -> bool:
        if track_id not in self._silent:
            self._silent[track_id] = (self._rng.random()
                                      < self.settings.silent_fraction)
        return self._silent[track_id]

    def is_observable(self, track_id: str) -> bool:
        """Could the station see this aircraft at all?

        True when it has ADS-B Out or when it transmits on the radio. Both
        decisions were already taken during the run, so this accessor only
        *reads* them: scoring cannot draw a new random number and therefore
        cannot change the run it is scoring. An unknown aircraft is treated as
        invisible, which is the conservative answer.
        """
        if self._adsb.get(track_id, False):
            return True
        return not self._silent.get(track_id, True)

    # ------------------------------------------------------------------
    def observe(self, aircraft: list[TruthAircraft],
                now_s: float) -> list[Observation]:
        """Measured (ADS-B) observations of one simulation step."""
        result: list[Observation] = []
        for truth in aircraft:
            if not self._has_adsb(truth.track_id):
                self.counters['not_equipped'] += 1
                continue
            if self._rng.random() < self.settings.dropout_probability:
                self.counters['dropouts'] += 1
                continue
            sigma_nm = self.settings.position_sigma_nm
            lat_deg, lon_deg = geo.latlon_from_offset(
                truth.lat_deg, truth.lon_deg,
                self._rng.gauss(0.0, sigma_nm),
                self._rng.gauss(0.0, sigma_nm))
            result.append(Observation(
                track_id=truth.track_id, received_at_s=now_s, source=ADSB,
                lat_deg=lat_deg, lon_deg=lon_deg,
                alt_ft=truth.alt_ft + self._rng.gauss(
                    0.0, self.settings.altitude_sigma_ft),
                gs_kt=max(0.0, truth.gs_kt + self._rng.gauss(
                    0.0, self.settings.speed_sigma_kt)),
                trk_deg=(truth.trk_deg + self._rng.gauss(
                    0.0, self.settings.track_sigma_deg)) % 360.0,
                vs_fpm=truth.vs_fpm, callsign=truth.callsign,
                sigma_nm=sigma_nm, on_ground=truth.on_ground))
            self.counters['position_updates'] += 1
        return result

    def radio_call(self, truth: TruthAircraft,
                   now_s: float) -> Observation | None:
        """One leg call, if this aircraft makes it and nobody steps on it."""
        if self._is_silent(truth.track_id):
            return None
        if self._announced.get(truth.track_id) == truth.leg:
            return None
        self._announced[truth.track_id] = truth.leg
        if self._rng.random() > self.settings.radio_call_probability:
            return None
        if now_s - self._last_call_s < self.settings.step_on_window_s:
            self.counters['calls_lost'] += 1
            return None
        self._last_call_s = now_s
        self.counters['radio_calls'] += 1
        # No position: the call only says which leg the aircraft is on. NaN is
        # deliberate - any code that reads it is using truth it does not have.
        return Observation(
            track_id=truth.track_id, received_at_s=now_s, source=RADIO,
            lat_deg=math.nan, lon_deg=math.nan,
            callsign=truth.callsign, leg_call=truth.leg,
            sigma_nm=0.0)
