"""Pattern-leg classification from measured position, heading and altitude.

The classifier answers one question per track: which leg of the standard
left-hand pattern is this aircraft on? It uses only what a receiver can see -
position in the runway frame, track over ground, altitude above the field and
ground speed - plus the geometry every pilot flies.

Hysteresis matters: a single noisy sample must not relabel an aircraft, because
the leg label drives the ETA model and every advisory downstream. A new leg is
accepted only after ``leg_confirm_updates`` consistent updates, or immediately
when the classifier is very confident (``leg_confirm_confidence``).

Nothing here knows the truth about the simulation it is watching.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from . import config as cfg
from . import geo
from .airport import PatternGeometry
from .types import BASE, DOWNWIND, ENTRY, FINAL, Track, UNKNOWN

#: Heading each leg is flown on, relative to the runway heading [deg].
LEG_HEADING_OFFSET = {ENTRY: 180.0, DOWNWIND: 180.0, BASE: 90.0, FINAL: 0.0}

#: Distance at which a leg mismatch costs this much score [nm per degree].
HEADING_PENALTY_NM_PER_DEG = 0.010


@dataclass
class _Pending:
    """How many consecutive updates support a new leg."""

    leg: str
    count: int = 0


@dataclass
class LegClassifier:
    """Classifies tracks into ENTRY / DOWNWIND / BASE / FINAL / DEPARTURE."""

    geometry: PatternGeometry
    settings: cfg.EngineSettings = field(default_factory=cfg.EngineSettings)
    #: Last accepted leg per track id (the hysteresis memory).
    legs: dict[str, str] = field(default_factory=dict)
    _pending: dict[str, _Pending] = field(default_factory=dict)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def classify(self, track: Track) -> tuple[str, float]:
        """Return the (leg, confidence 0..1) of one track."""
        leg, confidence = self._score(track)
        previous = self.legs.get(track.track_id)
        if previous is None:
            self.legs[track.track_id] = leg
            return leg, confidence
        if leg == previous:
            self._pending.pop(track.track_id, None)
            return leg, confidence
        if confidence < self.settings.leg_confirm_confidence:
            # Too uncertain to even count towards a switch: this is the noise
            # the hysteresis exists for.
            return previous, confidence * 0.5
        pending = self._pending.get(track.track_id)
        if pending is None or pending.leg != leg:
            pending = _Pending(leg)
            self._pending[track.track_id] = pending
        pending.count += 1
        if pending.count >= self.settings.leg_confirm_updates:
            self.legs[track.track_id] = leg
            self._pending.pop(track.track_id, None)
            return leg, confidence
        # Keep the old label, and say so in the confidence.
        return previous, confidence * 0.5

    def forget(self, track_id: str) -> None:
        self.legs.pop(track_id, None)
        self._pending.pop(track_id, None)

    def reset(self) -> None:
        self.legs.clear()
        self._pending.clear()

    # ------------------------------------------------------------------
    # Scoring
    # ------------------------------------------------------------------
    def _score(self, track: Track) -> tuple[str, float]:
        """Score every leg and return the best one with its confidence."""
        if track.on_ground:
            return UNKNOWN, 0.9
        distance_nm = self.geometry.distance_to_threshold_nm(
            track.lat_deg, track.lon_deg)
        if distance_nm > self.settings.track_radius_nm:
            return UNKNOWN, 0.5
        agl_ft = self.geometry.altitude_agl_ft(track.alt_ft)
        if agl_ft > self.settings.pattern_altitude_agl_ft + 800.0:
            return UNKNOWN, 0.6        # overflight, not pattern traffic
        if (distance_nm < self.settings.landing_radius_nm * 1.2
                and agl_ft < self.settings.landing_height_ft):
            return FINAL, 0.95

        point = self.geometry.offset(track.lat_deg, track.lon_deg)
        scores: dict[str, float] = {}
        for leg, (start, end) in self.geometry.leg_paths().items():
            path_distance = geo.distance_point_to_segment_nm(point, start, end)
            target = (self.geometry.heading_deg
                      + LEG_HEADING_OFFSET[leg]) % 360.0
            heading_error = abs(geo.wrap180(track.trk_deg - target))
            scores[leg] = (path_distance
                           + HEADING_PENALTY_NM_PER_DEG * heading_error)
        ordered = sorted(scores.items(), key=lambda item: item[1])
        best_leg, best = ordered[0]
        second = ordered[1][1] if len(ordered) > 1 else best + 1.0
        margin = (second - best) / max(second, 0.5)
        closeness = max(0.0, 1.0 - best / 1.2)
        confidence = min(1.0, max(0.0, 0.6 * closeness + 0.4 * margin))
        if best > 1.2:
            return UNKNOWN, max(0.3, confidence)
        return best_leg, confidence
