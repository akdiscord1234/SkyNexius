"""Reference baselines: first-come-first-served and a leg-priority rule set.

Two comparison models, both deliberately simple enough to explain in one
sentence, so the report can say what the physics and ML models add:

* **FCFS** - aircraft land in the order they were first seen. This is the
  "no sequencing intelligence at all" reference (and the old project's
  first-come-first-served sequencer reduced to its ordering decision).
* **rules** - order by pattern progress: FINAL before BASE before DOWNWIND
  before ENTRY, then by distance. This mimics a pilot who only listens to leg
  calls, which is what most non-towered traffic actually has.

Neither model issues instructions; both only produce an ETA for the same
ordering machinery.
"""

from __future__ import annotations

from .. import config as cfg
from .. import geo
from ..airport import PatternGeometry
from ..types import BASE, DEPARTURE, DOWNWIND, ENTRY, FINAL, UNKNOWN, Track
from .base import Prediction

#: Extra seconds added to a leg's ETA so progress dominates distance.
LEG_PENALTY_S = {FINAL: 0.0, BASE: 30.0, DOWNWIND: 60.0, ENTRY: 90.0,
                 UNKNOWN: 120.0}


class FCFSPredictor:
    """Landing order = order of first appearance in the observations."""

    name = 'fcfs'
    label = 'FCFS reference'
    description = ('aircraft land in the order they were first seen; the '
                   'no-intelligence reference')

    def predict(self, track: Track, geometry: PatternGeometry,
                settings: cfg.EngineSettings, now_s: float) -> Prediction:
        if track.leg == DEPARTURE:
            return Prediction()
        duration_s = self._nominal_duration_s(geometry, settings)
        eta_s = track.first_seen_s + duration_s
        sigma_s = max(settings.eta_floor_s, 0.10 * duration_s)
        return Prediction(max(eta_s, now_s), sigma_s)

    @staticmethod
    def _nominal_duration_s(geometry: PatternGeometry,
                            settings: cfg.EngineSettings) -> float:
        """One circuit at the nominal pattern speed [s]."""
        length_nm = (geo.path_length_nm(geometry.entry_join,
                                        [geometry.downwind_start,
                                         geometry.abeam,
                                         geometry.final_fix,
                                         geometry.threshold]))
        return length_nm / settings.pattern_speed_kt * 3600.0


class RulesPredictor:
    """Leg-progress heuristic: the aircraft ahead in the pattern lands first."""

    name = 'rules'
    label = 'Rules reference'
    description = ('leg-priority rule set (final, base, downwind, entry) then '
                   'distance; the "pilot listening to CTAF calls" baseline')

    def predict(self, track: Track, geometry: PatternGeometry,
                settings: cfg.EngineSettings, now_s: float) -> Prediction:
        if track.leg == DEPARTURE:
            return Prediction()
        distance_nm = geometry.distance_to_threshold_nm(track.lat_deg,
                                                        track.lon_deg)
        speed_kt = max(track.gs_kt, settings.min_speed_kt)
        eta_s = (now_s + distance_nm / speed_kt * 3600.0
                 + LEG_PENALTY_S.get(track.leg, 120.0))
        sigma_s = (settings.eta_floor_s + settings.eta_bias * (eta_s - now_s)
                   + 0.5 * LEG_PENALTY_S.get(track.leg, 120.0))
        return Prediction(eta_s, sigma_s)
