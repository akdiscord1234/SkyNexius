"""Traffic source backed by the deterministic pattern simulation.

The simulation produces truth; :class:`~skynexius.sources.sensor.SensorModel`
turns it into observations (ADS-B coverage, noise, dropouts, radio calls) and
only those reach the engine. The truth view stays inside this module and is
used by the Settings tab's "show ground truth" debug toggle - simulation only,
default off - never by the engine.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..engine import config as cfg
from ..engine.airport import PatternGeometry
from ..engine.source import SourceMeta
from ..engine.types import SIM, Observation
from ..sim.pattern_sim import PatternSim
from .sensor import SensorModel, SensorSettings, TruthAircraft


@dataclass
class SimSource:
    """A pattern simulation, observed through a sensor model."""

    airport: cfg.AirportSpec = field(default_factory=cfg.get_airport)
    settings: cfg.EngineSettings = field(default_factory=cfg.EngineSettings)
    sensor_settings: SensorSettings = field(default_factory=SensorSettings)
    seed: int = 0
    duration_s: float = 1800.0
    headway_s: float = 150.0
    dt_s: float = 1.0
    sim: PatternSim = field(init=False)
    sensor: SensorModel = field(init=False)
    meta: SourceMeta = field(init=False)
    _t_s: float = field(default=0.0, init=False)
    _started: bool = field(default=False, init=False)

    def __post_init__(self) -> None:
        geometry = PatternGeometry(self.airport, self.settings)
        self.sim = PatternSim(geometry=geometry, settings=self.settings,
                              seed=self.seed, headway_s=self.headway_s,
                              duration_s=self.duration_s)
        self.sensor = SensorModel(self.sensor_settings, seed=self.seed)
        self.meta = SourceMeta(
            kind=SIM, name='pattern simulation', seed=self.seed,
            start_s=0.0, end_s=self.duration_s,
            notes={'headway_s': self.headway_s,
                   'adsb_fraction': self.sensor_settings.adsb_fraction,
                   'sensor_seed': self.seed})

    # ------------------------------------------------------------------
    def start(self) -> None:
        self.sim.reset()
        self.sensor.reset()
        self._t_s = 0.0
        self._started = True

    def observations(self, now_s: float) -> list[Observation]:
        """Step the simulation up to ``now_s`` and return what was observed."""
        batch: list[Observation] = []
        target = min(now_s, self.duration_s)
        while self._t_s < target - 1e-9:
            self._t_s = min(self._t_s + self.dt_s, target)
            self.sim.step(self._t_s, self.dt_s)
            truth = self.sim.truth()
            batch.extend(self.sensor.observe(truth, self._t_s))
            for aircraft in truth:
                call = self.sensor.radio_call(aircraft, self._t_s)
                if call is not None:
                    batch.append(call)
        return batch

    def stop(self) -> None:
        self._started = False

    @property
    def finished(self) -> bool:
        return self._t_s >= self.duration_s and self.sim.finished

    #: --- scoring only, after the run --------------------------------------
    def truth_landings(self) -> dict[str, float]:
        """Observed landing times, restricted to aircraft the station could see.

        Called by the scorer **after** the run, never by the engine. A landing
        is only graded when the aircraft appeared on ADS-B or transmitted on the
        radio: traffic that was both unequipped and silent could not be observed
        at all, so grading the engine on it would be unfair. The counts are
        reported alongside every metric so the exclusion is visible.
        """
        return {callsign: t_s for callsign, t_s in self.sim.landings
                if self.sensor.is_observable(callsign)}

    #: --- debug only, simulation only -------------------------------------
    def ground_truth(self) -> list[TruthAircraft]:
        """Current simulation truth.

        The Settings tab shows this only when the debug toggle is on and the
        source is ``SIM``; the engine has no access to it (it never imports
        this module).
        """
        return self.sim.truth()
