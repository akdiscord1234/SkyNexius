"""Fusion of measured (ADS-B) tracks and radio-only ghost tracks.

Two sources of information about the same traffic:

* a **measured track** - position, altitude, speed, track (ADS-B, replay or the
  simulation's sensor model), 1-sigma error ``adsb_sigma_nm``;
* a **radio call** - a leg name only ("downwind", "base", "final"). It carries
  no position, so it becomes a *ghost* track placed at the middle of that leg
  with a large uncertainty that grows while the call is not refreshed.

Rules that keep this honest:

1. a radio call never overwrites a measured position - it only adds
   ``leg_hint`` to an existing track or creates a ghost;
2. a ghost is promoted to a measured track when a measurement of the same
   callsign falls inside the association gate;
3. both decay: measured tracks after ``adsb_timeout_s``, ghosts after
   ``ghost_ttl_s``.

No ground truth is involved: every value here comes from observations.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from . import config as cfg
from . import geo
from .airport import PatternGeometry
from .types import BASE, DOWNWIND, ENTRY, FINAL, RADIO, Track

#: Radio words -> leg names. Pilots say "turning downwind", not "DOWNWIND".
LEG_WORDS = {
    'ENTERING': ENTRY, 'ENTRY': ENTRY, 'INBOUND': ENTRY, 'ARRIVAL': ENTRY,
    'DOWNWIND': DOWNWIND, 'BASE': BASE, 'FINAL': FINAL,
    'SHORT FINAL': FINAL, 'LONG FINAL': FINAL,
}


def normalize_leg_call(word: str | None) -> str | None:
    """Map a spoken leg name to an engine leg, or ``None`` if it is not one."""
    if not word:
        return None
    return LEG_WORDS.get(' '.join(str(word).upper().split()))


@dataclass
class _TrackState:
    """Mutable bookkeeping of one fused track (not exposed to the UI)."""

    track_id: str
    callsign: str
    is_ghost: bool
    lat_deg: float
    lon_deg: float
    alt_ft: float = 0.0
    gs_kt: float = 0.0
    trk_deg: float = 0.0
    vs_fpm: float = 0.0
    sigma_nm: float = 0.05
    first_seen_s: float = 0.0
    last_seen_s: float = 0.0
    leg_hint: str | None = None
    on_ground: bool = False

    def to_track(self) -> Track:
        return Track(
            track_id=self.track_id, callsign=self.callsign,
            is_ghost=self.is_ghost, lat_deg=self.lat_deg,
            lon_deg=self.lon_deg, alt_ft=self.alt_ft, gs_kt=self.gs_kt,
            trk_deg=self.trk_deg, vs_fpm=self.vs_fpm,
            sigma_nm=self.sigma_nm, first_seen_s=self.first_seen_s,
            last_seen_s=self.last_seen_s, leg_hint=self.leg_hint,
            on_ground=self.on_ground)


class TrackStore:
    """Builds and ages the fused track picture."""

    def __init__(self, geometry: PatternGeometry,
                 settings: cfg.EngineSettings | None = None) -> None:
        self.geometry = geometry
        self.settings = settings or cfg.EngineSettings()
        self.states: dict[str, _TrackState] = {}
        self.ghost_counter = 0
        self.counters = {'measured': 0, 'ghosts': 0, 'merges': 0,
                         'radio_updates': 0, 'expired': 0,
                         'identity_conflicts': 0}

    def update(self, now_s: float, observations) -> list[Track]:
        """Apply one batch of observations and return the current picture."""
        radio = [o for o in observations if o.source == RADIO]
        measured = [o for o in observations if o.source != RADIO]
        for observation in measured:
            self._apply_measured(now_s, observation)
        for observation in radio:
            self._apply_radio(now_s, observation)
        self._expire(now_s)
        self._resolve_identities()
        tracks = [state.to_track() for state in self.states.values()]
        # Measured tracks and fresh tracks win the display cap: a radio ghost
        # must never crowd out a real target when the picture is saturated.
        tracks.sort(key=lambda track: (track.is_ghost, -track.last_seen_s,
                                       track.track_id))
        return tracks[:self.settings.max_tracks]

    def _in_range(self, lat_deg: float, lon_deg: float) -> bool:
        return (self.geometry.distance_to_threshold_nm(lat_deg, lon_deg)
                <= self.settings.track_radius_nm)

    def _apply_measured(self, now_s: float, observation) -> None:
        if not self._in_range(observation.lat_deg, observation.lon_deg):
            return
        state = self.states.get(observation.track_id)
        if state is None:
            state = self._merge_ghost(now_s, observation.track_id, observation)
        if state is None:
            state = _TrackState(
                track_id=observation.track_id,
                callsign=observation.callsign, is_ghost=False,
                lat_deg=observation.lat_deg, lon_deg=observation.lon_deg,
                alt_ft=observation.alt_ft, gs_kt=observation.gs_kt,
                trk_deg=observation.trk_deg, vs_fpm=observation.vs_fpm,
                sigma_nm=observation.sigma_nm, first_seen_s=now_s,
                last_seen_s=now_s, on_ground=observation.on_ground)
            self.states[state.track_id] = state
            self.counters['measured'] += 1
            return
        state.lat_deg = observation.lat_deg
        state.lon_deg = observation.lon_deg
        state.alt_ft = observation.alt_ft
        state.gs_kt = observation.gs_kt
        state.trk_deg = observation.trk_deg
        state.vs_fpm = observation.vs_fpm
        state.sigma_nm = observation.sigma_nm
        state.last_seen_s = now_s
        state.on_ground = observation.on_ground
        if observation.callsign:
            state.callsign = observation.callsign

    def _merge_ghost(self, now_s: float, track_id: str,
                     observation) -> _TrackState | None:
        """Promote a ghost of the same callsign when the measurement is close."""
        for state in list(self.states.values()):
            if not state.is_ghost:
                continue
            if state.callsign.upper() != observation.callsign.upper():
                continue
            distance = geo.distance_nm(state.lat_deg, state.lon_deg,
                                       observation.lat_deg,
                                       observation.lon_deg)
            if distance > max(self.settings.fusion_gate_sigma
                              * state.sigma_nm, 0.2):
                continue
            self.states.pop(state.track_id, None)
            self.counters['merges'] += 1
            promoted = _TrackState(
                track_id=track_id, callsign=observation.callsign,
                is_ghost=False, lat_deg=observation.lat_deg,
                lon_deg=observation.lon_deg, alt_ft=observation.alt_ft,
                gs_kt=observation.gs_kt, trk_deg=observation.trk_deg,
                vs_fpm=observation.vs_fpm, sigma_nm=observation.sigma_nm,
                first_seen_s=state.first_seen_s, last_seen_s=now_s,
                leg_hint=state.leg_hint, on_ground=observation.on_ground)
            self.states[track_id] = promoted
            self.counters['measured'] += 1
            return promoted
        return None

    def _apply_radio(self, now_s: float, observation) -> None:
        leg = normalize_leg_call(observation.leg_call)
        if leg is None:
            return
        for state in self.states.values():
            if state.callsign.upper() != observation.callsign.upper():
                continue
            state.leg_hint = leg
            self.counters['radio_updates'] += 1
            if state.is_ghost:
                state.last_seen_s = now_s
                state.sigma_nm = self.settings.ghost_sigma_nm.get(leg, 1.0)
            return
        # No measured track and no ghost yet: place the ghost mid-leg.
        point = self._ghost_point(leg)
        lat_deg, lon_deg = self.geometry.to_latlon(point)
        self.ghost_counter += 1
        track_id = f'GHOST:{observation.callsign or self.ghost_counter}'
        distance_nm = self.geometry.distance_to_threshold_nm(lat_deg, lon_deg)
        self.states[track_id] = _TrackState(
            track_id=track_id, callsign=observation.callsign or track_id,
            is_ghost=True, lat_deg=lat_deg, lon_deg=lon_deg,
            alt_ft=self.geometry.glide_altitude_ft(distance_nm),
            gs_kt=self.geometry.leg_speed_kt(leg),
            trk_deg=self._leg_heading(leg),
            sigma_nm=self.settings.ghost_sigma_nm.get(leg, 1.0),
            first_seen_s=now_s, last_seen_s=now_s, leg_hint=leg)
        self.counters['ghosts'] += 1
        self.counters['radio_updates'] += 1

    def _ghost_point(self, leg: str) -> tuple[float, float]:
        """Middle of the leg a radio call refers to (north, east) [nm]."""
        paths = self.geometry.leg_paths()
        if leg in paths:
            start, end = paths[leg]
            return ((start[0] + end[0]) / 2.0, (start[1] + end[1]) / 2.0)
        if leg == FINAL:
            return self.geometry.final_fix
        return self.geometry.downwind_start

    def _leg_heading(self, leg: str) -> float:
        """Heading an aircraft flies on a leg [deg]."""
        heading = self.geometry.heading_deg
        if leg in (ENTRY, DOWNWIND):
            return (heading + 180.0) % 360.0
        if leg == BASE:
            return (heading + 90.0) % 360.0
        return heading

    def _expire(self, now_s: float) -> None:
        expired = []
        for track_id, state in self.states.items():
            limit = (self.settings.ghost_ttl_s if state.is_ghost
                     else self.settings.adsb_timeout_s)
            if now_s - state.last_seen_s > limit:
                expired.append(track_id)
        for track_id in expired:
            self.states.pop(track_id, None)
            self.counters['expired'] += 1

    def _resolve_identities(self) -> None:
        """Keep at most one track per callsign.

        A radio ghost and a measurement of the same aircraft can be farther
        apart than the association gate, for example when the call came in
        while the aircraft was still outside ADS-B reception. Left alone, both
        tracks reach the order and the same callsign appears twice, with a
        meaningless P(A before A). One aircraft identity means one track:

        * a measured track wins over a ghost (the measurement is the better
          position, and the ghost's leg call is transferred if the measured
          track has no newer hint);
        * otherwise the freshest track wins, with ``track_id`` as a
          deterministic tie-break.

        Two genuinely different aircraft broadcasting the same callsign are
        therefore merged. That is unavoidable without a second identity
        source, and it is counted (``identity_conflicts``) rather than silent.
        """
        groups: dict[str, list[_TrackState]] = {}
        for state in self.states.values():
            groups.setdefault(state.callsign.upper(), []).append(state)
        for states in groups.values():
            if len(states) < 2:
                continue
            states.sort(key=lambda item: (item.is_ghost, -item.last_seen_s,
                                          item.track_id))
            keep = states[0]
            for loser in states[1:]:
                if (loser.leg_hint is not None
                        and (keep.leg_hint is None
                             or loser.last_seen_s > keep.last_seen_s)):
                    keep.leg_hint = loser.leg_hint
                self.states.pop(loser.track_id, None)
                self.counters['identity_conflicts'] += 1

    def grow_sigma(self, track: Track, now_s: float) -> Track:
        """Return the track with uncertainty grown since its last refresh."""
        stale_s = max(0.0, now_s - track.last_seen_s)
        if track.is_ghost:
            sigma = (track.sigma_nm
                     + self.settings.ghost_sigma_growth_nm_s * stale_s)
        else:
            sigma = track.sigma_nm + 0.02 * stale_s
        return replace(track, sigma_nm=min(sigma, 3.0))

    def pop(self, track_id: str) -> None:
        """Remove a track (used when a landing is inferred)."""
        self.states.pop(track_id, None)

    def reset(self) -> None:
        """Forget every track (new run)."""
        self.states.clear()
        self.ghost_counter = 0
        for key in self.counters:
            self.counters[key] = 0
