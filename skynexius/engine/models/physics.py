"""Physics predictor: remaining path length divided by a forecast speed.

This is the primary model and the baseline every other model is compared with.
It is deliberately simple and explicit:

* the remaining path is measured along the legs of the pattern the classifier
  assigned (final only, or base + final, or downwind + base + final, ...);
* the speed is the current ground speed, floored on final to the approach speed
  and capped to the pattern envelope, so a 140 kt downwind does not "land" in
  half the time;
* the uncertainty combines position error, speed-forecast error, a relative
  path-assumption error and a distance term, with a floor.

Every constant comes from :class:`~skynexius.engine.config.EngineSettings`, so
a saved run states exactly which numbers produced it.
"""

from __future__ import annotations

import math

from .. import config as cfg
from .. import geo
from ..airport import PatternGeometry
from ..types import BASE, DEPARTURE, DOWNWIND, ENTRY, FINAL, Track
from .base import Prediction


class PhysicsPredictor:
    """Path/speed ETA with an analytic uncertainty."""

    name = 'physics'
    label = 'Physics predictor'
    description = ('remaining pattern path / forecast ground speed, with an '
                   'analytic 1-sigma from position, speed and path error')

    #: Fastest ground speed still treated as pattern traffic [kt].
    max_pattern_speed_kt = 140.0
    #: Below this speed a track has no usable speed and the leg nominal is used.
    min_usable_speed_kt = 20.0

    def predict(self, track: Track, geometry: PatternGeometry,
                settings: cfg.EngineSettings, now_s: float) -> Prediction:
        if track.leg == DEPARTURE:
            return Prediction()
        point = geometry.offset(track.lat_deg, track.lon_deg)
        waypoints = geometry.waypoints_from(track.leg, point)
        if waypoints is None:
            return Prediction()
        path_nm = geo.path_length_nm(point, waypoints)
        speed_kt = self._speed_kt(track, geometry, settings)
        eta_time_s, mean_speed_kt = self._time_s(path_nm, track, speed_kt,
                                                 settings)
        sigma_s = self._sigma_s(path_nm, mean_speed_kt, track.sigma_nm,
                                eta_time_s, settings)
        return Prediction(eta_s=now_s + eta_time_s, sigma_s=sigma_s)

    @staticmethod
    def _time_s(path_nm: float, track: Track, speed_kt: float,
                settings: cfg.EngineSettings) -> tuple[float, float]:
        """(time to threshold, mean speed used) for the remaining path.

        On final, an aircraft above the approach speed is assumed to decelerate
        to it over the remaining distance. With constant deceleration the mean
        speed is ``(v + v_final) / 2``, so the time is ``2 * path / (v + v_final)``.
        Without this, a 120 kt aircraft two miles out would be predicted to land
        in 60 s instead of about 76 s.
        """
        if (settings.model_final_deceleration
                and track.leg == FINAL
                and speed_kt > settings.final_speed_kt):
            mean_speed_kt = 0.5 * (speed_kt + settings.final_speed_kt)
            return path_nm / mean_speed_kt * 3600.0, mean_speed_kt
        return path_nm / speed_kt * 3600.0, speed_kt

    def _speed_kt(self, track: Track, geometry: PatternGeometry,
                  settings: cfg.EngineSettings) -> float:
        speed = track.gs_kt
        if speed < self.min_usable_speed_kt:
            speed = geometry.leg_speed_kt(track.leg)
        if track.leg == FINAL:
            return min(max(speed, settings.final_speed_kt),
                       self.max_pattern_speed_kt)
        if track.leg in (BASE, DOWNWIND, ENTRY):
            return min(max(speed, settings.slow_speed_kt),
                       self.max_pattern_speed_kt)
        return min(max(speed, settings.min_speed_kt), 200.0)

    @staticmethod
    def _sigma_s(path_nm: float, speed_kt: float, sigma_nm: float,
                 eta_time_s: float, settings: cfg.EngineSettings) -> float:
        """1-sigma of the ETA [s] from independent error terms."""
        var_position = (sigma_nm / speed_kt * 3600.0) ** 2
        var_speed = (path_nm * settings.speed_sigma_kt
                     / (speed_kt ** 2) * 3600.0) ** 2
        var_path = (settings.eta_bias * eta_time_s) ** 2
        var_distance = (settings.eta_distance_sigma_s_per_nm * path_nm) ** 2
        return (math.sqrt(var_position + var_speed + var_path + var_distance)
                + settings.eta_floor_s)
