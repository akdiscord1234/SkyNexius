"""Deterministic pattern simulation: the traffic the sensor model degrades.

Aircraft enter at the 45 degree entry, fly downwind, base and final at pattern
speeds, and land. No physics beyond constant speed along straight legs: that is
enough to exercise fusion, classification, ordering and the breakdown detector,
and it is fully deterministic for a given seed.

This module is the *only* place in the simulation that knows where the aircraft
really are. Everything the engine sees comes out of
:class:`skynexius.sources.sensor.SensorModel`.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field

from ..engine import config as cfg
from ..engine import geo
from ..engine.airport import PatternGeometry
from ..engine.types import BASE, DOWNWIND, ENTRY, FINAL

#: Callsigns of the simulated aircraft (US registrations, N-numbers).
CALLSIGNS = ('N571AB', 'N824CD', 'N390EF', 'N112GH', 'N645JK', 'N908LM',
             'N233NP', 'N477QR', 'N801ST', 'N556UV')

#: leg index -> leg name, once that waypoint has been reached.
_LEG_BY_INDEX = {1: DOWNWIND, 2: BASE, 3: FINAL}


@dataclass
class SimAircraft:
    """One aircraft of the simulation, in the local (north, east) frame [nm]."""

    track_id: str
    callsign: str
    point: tuple[float, float]
    leg: str
    leg_index: int
    waypoints: list[tuple[float, float]]
    speed_kt: float
    alt_ft: float
    trk_deg: float
    born_s: float
    vs_fpm: float = 0.0
    on_ground: bool = False


@dataclass
class PatternSim:
    """A stream of arrivals flying the standard left-hand pattern."""

    geometry: PatternGeometry
    settings: cfg.EngineSettings = field(default_factory=cfg.EngineSettings)
    seed: int = 0
    headway_s: float = 150.0
    duration_s: float = 1800.0
    max_aircraft: int = 6
    aircraft: list[SimAircraft] = field(default_factory=list)
    landings: list[tuple[str, float]] = field(default_factory=list)
    _rng: random.Random = field(init=False, repr=False)
    _next_spawn_s: float = field(default=0.0, init=False)
    _spawned: int = field(default=0, init=False)

    def __post_init__(self) -> None:
        self._rng = random.Random(self.seed)

    def reset(self) -> None:
        self._rng = random.Random(self.seed)
        self.aircraft.clear()
        self.landings.clear()
        self._next_spawn_s = 0.0
        self._spawned = 0

    # ------------------------------------------------------------------
    def step(self, now_s: float, dt_s: float = 1.0) -> None:
        """Advance every aircraft and spawn the next arrival when due."""
        if now_s >= self._next_spawn_s and len(self.aircraft) < self.max_aircraft:
            self._spawn(now_s)
            self._next_spawn_s = now_s + self.headway_s
        for aircraft in list(self.aircraft):
            self._advance(aircraft, now_s, dt_s)

    def _spawn(self, now_s: float) -> None:
        callsign = CALLSIGNS[self._spawned % len(CALLSIGNS)]
        self._spawned += 1
        start = self.geometry.entry_join
        start = (start[0] + self._rng.uniform(-0.15, 0.15),
                 start[1] + self._rng.uniform(-0.15, 0.15))
        self.aircraft.append(SimAircraft(
            track_id=callsign, callsign=callsign, point=start, leg=ENTRY,
            leg_index=0,
            waypoints=[self.geometry.downwind_start, self.geometry.abeam,
                       self.geometry.final_fix, self.geometry.threshold],
            speed_kt=self.settings.pattern_speed_kt,
            alt_ft=self.geometry.pattern_alt_ft,
            trk_deg=(self.geometry.heading_deg + 180.0) % 360.0,
            born_s=now_s))

    def _advance(self, aircraft: SimAircraft, now_s: float,
                 dt_s: float) -> None:
        remaining_nm = aircraft.speed_kt / 3600.0 * dt_s
        while remaining_nm > 0.0 and aircraft.leg_index < len(aircraft.waypoints):
            target = aircraft.waypoints[aircraft.leg_index]
            dx = target[0] - aircraft.point[0]
            dy = target[1] - aircraft.point[1]
            distance = math.hypot(dx, dy)
            if distance > 1e-9:
                aircraft.trk_deg = geo.heading_of(dx, dy)
            if distance <= remaining_nm:
                aircraft.point = target
                remaining_nm -= distance
                aircraft.leg_index += 1
                self._enter_leg(aircraft)
            else:
                aircraft.point = (
                    aircraft.point[0] + dx / distance * remaining_nm,
                    aircraft.point[1] + dy / distance * remaining_nm)
                remaining_nm = 0.0
            self._update_altitude(aircraft)
        if aircraft.leg_index >= len(aircraft.waypoints):
            self.aircraft.remove(aircraft)
            self.landings.append((aircraft.callsign, now_s))

    def _enter_leg(self, aircraft: SimAircraft) -> None:
        """Update the leg after reaching a waypoint."""
        leg = _LEG_BY_INDEX.get(aircraft.leg_index)
        if leg is None:
            return
        aircraft.leg = leg
        aircraft.speed_kt = (self.settings.final_speed_kt if leg == FINAL
                             else self.settings.pattern_speed_kt)

    def _update_altitude(self, aircraft: SimAircraft) -> None:
        """Pattern altitude until the final, then the nominal glide path."""
        distance_nm = math.hypot(aircraft.point[0], aircraft.point[1])
        if aircraft.leg == FINAL:
            target = self.geometry.glide_altitude_ft(distance_nm)
            aircraft.vs_fpm = (target - aircraft.alt_ft) * 60.0
            aircraft.alt_ft = target
        else:
            aircraft.vs_fpm = 0.0
            aircraft.alt_ft = self.geometry.pattern_alt_ft

    # ------------------------------------------------------------------
    def truth(self) -> list:
        """Current truth, as :class:`~skynexius.sources.sensor.TruthAircraft`."""
        from ..sources.sensor import TruthAircraft
        result = []
        for aircraft in self.aircraft:
            lat_deg, lon_deg = self.geometry.to_latlon(aircraft.point)
            result.append(TruthAircraft(
                track_id=aircraft.track_id, callsign=aircraft.callsign,
                lat_deg=lat_deg, lon_deg=lon_deg, alt_ft=aircraft.alt_ft,
                gs_kt=aircraft.speed_kt, trk_deg=aircraft.trk_deg,
                vs_fpm=aircraft.vs_fpm, leg=aircraft.leg))
        return result

    @property
    def finished(self) -> bool:
        return self._next_spawn_s >= self.duration_s and not self.aircraft
