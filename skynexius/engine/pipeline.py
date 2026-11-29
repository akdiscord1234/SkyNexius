"""The engine: one update call in, one snapshot out.

    observations -> fusion -> classifier -> ETA -> order -> breakdowns -> text

Two properties are enforced by construction:

* the only input is ``(now_s, observations)``; there is no parameter, field or
  import that could carry simulation truth;
* every stage is deterministic given the seed and the observations, so a saved
  run can be reproduced from its settings and its input data.
"""

from __future__ import annotations

from dataclasses import replace

from . import advisories as advisory_text
from . import config as cfg
from . import geo
from .airport import PatternGeometry
from .breakdown import BreakdownDetector
from .classifier import LegClassifier
from .fusion import TrackStore
from .models import MODEL_ORDER, Prediction, get_model
from .order import OrderModel
from .types import FINAL, RADIO, Snapshot, Track


class Engine:
    """Fuses observations, predicts the landing order and raises breakdowns."""

    def __init__(self, airport: cfg.AirportSpec | None = None,
                 settings: cfg.EngineSettings | None = None,
                 seed: int = 0, primary_model: str = 'physics') -> None:
        self.airport = airport or cfg.get_airport()
        self.settings = settings or cfg.EngineSettings()
        self.seed = int(seed)
        self.geometry = PatternGeometry(self.airport, self.settings)
        self.store = TrackStore(self.geometry, self.settings)
        self.classifier = LegClassifier(self.geometry, self.settings)
        self.order_model = OrderModel(self.seed, self.settings)
        self.detector = BreakdownDetector(self.settings)
        self.primary_model = primary_model
        self.predictor = get_model(primary_model)
        self.landings: list[tuple[str, float]] = []
        self._landed_at: dict[str, float] = {}
        #: Callsigns already counted as landed and not yet seen airborne again.
        self._landed: set[str] = set()
        self.runway_free_at_s = 0.0
        self.t_s = 0.0
        self.counters = {'updates': 0, 'landings': 0, 'order_flips': 0,
                         'breakdowns': 0}

    def reset(self) -> None:
        """Return the engine to its initial state (same seed)."""
        self.store.reset()
        self.classifier.reset()
        self.order_model.reset()
        self.detector.reset()
        self.landings.clear()
        self._landed_at.clear()
        self._landed.clear()
        self.runway_free_at_s = 0.0
        self.t_s = 0.0
        for key in self.counters:
            self.counters[key] = 0

    # ------------------------------------------------------------------
    def update(self, now_s: float, observations) -> Snapshot:
        """Consume one batch of observations and produce a snapshot."""
        self.t_s = now_s
        observations = self._suppress_after_landing(now_s, observations)
        raw_tracks = self.store.update(now_s, observations)
        tracks: list[Track] = []
        for raw in raw_tracks:
            track = self.store.grow_sigma(raw, now_s)
            leg, confidence = self.classifier.classify(track)
            # Predict on the freshly classified leg: using the raw track would
            # make the first update fall back to the straight-in assumption and
            # every leg change use the previous leg for one cycle.
            classified = replace(track, leg=leg, leg_confidence=confidence)
            prediction = self.predictor.predict(classified, self.geometry,
                                                self.settings, now_s)
            tracks.append(replace(classified, eta_s=prediction.eta_s,
                                  eta_sigma_s=prediction.sigma_s))

        new_landings = self._infer_landings(now_s, tracks)
        tracks = [track for track in tracks
                  if track.track_id in self.store.states]

        order = self.order_model.rank(tracks)
        breakdowns = self.detector.update(now_s, tracks, order,
                                          self.runway_free_at_s)
        advisories = advisory_text.advisories_for(order.entries, breakdowns,
                                                  now_s, self.settings)

        self.counters['updates'] += 1
        self.counters['landings'] += len(new_landings)
        self.counters['order_flips'] += order.flips
        self.counters['breakdowns'] += len(breakdowns)
        counters = dict(self.store.counters)
        counters.update(self.counters)
        return Snapshot(t_s=now_s, tracks=tuple(tracks), order=order.entries,
                        pairs=order.pairs, breakdowns=breakdowns,
                        advisories=advisories,
                        landings=tuple(new_landings),
                        runway_free_at_s=self.runway_free_at_s,
                        counters=counters)

    # ------------------------------------------------------------------
    def _suppress_after_landing(self, now_s: float, observations):
        """Ignore further measurements of an aircraft just inferred as landed.

        Without this, the rollout after the threshold would be counted as a new
        landing on every update. Radio calls are not suppressed: a second
        circuit is real and must reappear.
        """
        limit = self.settings.landing_dedup_s
        kept = []
        for observation in observations:
            if observation.source == RADIO:
                kept.append(observation)
                continue
            key = observation.callsign or observation.track_id
            landed_at = self._landed_at.get(key)
            if landed_at is not None and now_s - landed_at < limit:
                continue
            kept.append(observation)
        return kept

    # ------------------------------------------------------------------
    def _infer_landings(self, now_s: float,
                        tracks: list[Track]) -> list[tuple[str, float]]:
        """Drop aircraft that have reached the threshold, from observations.

        This is *not* ground truth: the engine only knows what a receiver sees.
        A track within ``landing_radius_nm`` of the threshold and either on the
        ground or low on final is treated as landed, the runway is marked
        occupied for ``runway_occupancy_s``, and the track is removed.

        A landed aircraft is dropped from the order either way - it is no
        longer traffic. It is only *counted* once per visit, so an aircraft that
        parks inside the detection radius and keeps transmitting from there is
        not reported as landing again every ``landing_dedup_s``. Seeing it
        airborne above ``landing_height_ft`` again means it went around or
        departed, so its next arrival counts as a new landing.
        """
        landed: list[tuple[str, float]] = []
        for track in tracks:
            if track.is_ghost:
                continue
            agl_ft = self.geometry.altitude_agl_ft(track.alt_ft)
            if not track.on_ground and agl_ft > self.settings.landing_height_ft:
                self._landed.discard(track.callsign)
            distance_nm = self.geometry.distance_to_threshold_nm(
                track.lat_deg, track.lon_deg)
            if distance_nm > self.settings.landing_radius_nm:
                continue
            # Two independent tests, because a feed can fail either one:
            # * a receiver that reports the aircraft on the ground near the
            #   threshold has seen it land, whatever its leg or height;
            # * a feed that freezes altitude on touchdown never reports a low
            #   height, so a FINAL track low over the threshold counts too.
            touched_down = (track.on_ground
                            or (track.leg == FINAL
                                and agl_ft <= self.settings.landing_height_ft))
            if not touched_down:
                continue
            previous = self._landed_at.get(track.callsign)
            if (track.callsign not in self._landed
                    and (previous is None
                         or now_s - previous >= self.settings.landing_dedup_s)):
                landed.append((track.callsign, now_s))
                self.landings.append((track.callsign, now_s))
                self._landed.add(track.callsign)
                self.runway_free_at_s = (now_s
                                         + self.settings.runway_occupancy_s)
            self._landed_at[track.callsign] = now_s
            self.store.pop(track.track_id)
            self.classifier.forget(track.track_id)
        return landed

    # ------------------------------------------------------------------
    def predictions(self, tracks: list[Track],
                    now_s: float) -> dict[str, dict[str, Prediction]]:
        """Every model's prediction for every track (Model Testing tab)."""
        result: dict[str, dict[str, Prediction]] = {}
        for name in MODEL_ORDER:
            model = get_model(name)
            result[name] = {
                track.track_id: model.predict(track, self.geometry,
                                              self.settings, now_s)
                for track in tracks}
        return result

    def airport_state(self) -> dict:
        """Static airport facts a UI may show (read-only, no truth)."""
        return {
            'code': self.airport.code, 'name': self.airport.name,
            'runway': self.airport.runway,
            'ctaf_mhz': self.airport.ctaf_mhz,
            'elevation_ft': self.airport.elevation_ft,
            'threshold': [self.airport.threshold_lat_deg,
                          self.airport.threshold_lon_deg],
            'heading_deg': self.airport.runway_heading_deg,
            'length_ft': self.airport.runway_length_ft,
            'threshold_offset_nm': geo.distance_nm(
                self.airport.threshold_lat_deg,
                self.airport.threshold_lon_deg,
                self.airport.lat_deg, self.airport.lon_deg),
        }
