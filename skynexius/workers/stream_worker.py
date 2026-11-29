"""Background traffic stream for the UI.

A ``QThread`` drives a traffic source through the engine and emits snapshots.
The UI thread only ever receives immutable :class:`Snapshot` objects, so a slow
paint or a modal dialog can never stall the simulation, and the engine stays
free of Qt (it lives here, in the worker, not in the widgets).

Pacing: one simulation second per ``tick_s``, sleeping ``wall_ms`` between
steps (25 ms = about 40x real time). Snapshots are emitted every
``emit_every`` steps, which keeps repainting at a few hertz instead of 40.
"""

from __future__ import annotations

from PyQt6.QtCore import QThread, pyqtSignal

from ..engine import Engine
from ..engine import config as cfg
from ..sources.sim_source import SimSource


class StreamWorker(QThread):
    """Runs a pattern simulation through the engine, off the UI thread."""

    snapshot_ready = pyqtSignal(object)
    progress = pyqtSignal(int, int)          # simulated seconds, duration
    status = pyqtSignal(str)                 # 'starting' | 'running' | ...
    failed = pyqtSignal(str)
    finished_run = pyqtSignal(object)        # counters/landings summary

    def __init__(self, airport: cfg.AirportSpec | None = None,
                 settings: cfg.EngineSettings | None = None,
                 seed: int = 0, duration_s: float = 1800.0,
                 headway_s: float = 90.0, tick_s: float = 1.0,
                 wall_ms: int = 25, emit_every: int = 5,
                 parent=None) -> None:
        super().__init__(parent)
        self.airport = airport or cfg.get_airport()
        self.settings = settings or cfg.EngineSettings()
        self.seed = int(seed)
        self.duration_s = float(duration_s)
        self.headway_s = float(headway_s)
        self.tick_s = float(tick_s)
        self.wall_ms = int(wall_ms)
        self.emit_every = max(1, int(emit_every))
        self.engine = Engine(self.airport, self.settings, seed=self.seed)
        self._stop = False

    # ------------------------------------------------------------------
    def request_stop(self) -> None:
        """Ask the loop to end at the next tick (safe from the UI thread)."""
        self._stop = True

    def run(self) -> None:                   # noqa: D401 - QThread entry point
        source = SimSource(airport=self.airport, settings=self.settings,
                           seed=self.seed, duration_s=self.duration_s,
                           headway_s=self.headway_s)
        self.status.emit('starting')
        try:
            source.start()
            self.status.emit('running')
            t_s = 0.0
            steps = 0
            while not self._stop and t_s <= self.duration_s:
                snapshot = self.engine.update(
                    t_s, source.observations(t_s))
                if steps % self.emit_every == 0:
                    self.snapshot_ready.emit(snapshot)
                self.progress.emit(int(t_s), int(self.duration_s))
                steps += 1
                t_s += self.tick_s
                if self.wall_ms > 0:
                    self.msleep(self.wall_ms)
            self.status.emit('stopped' if self._stop else 'finished')
            self.finished_run.emit({
                'updates': self.engine.counters['updates'],
                'landings': [callsign for callsign, _ in self.engine.landings],
                'counters': dict(self.engine.counters),
                'source': source.meta.name,
            })
        except Exception as error:           # pragma: no cover - reported to UI
            self.failed.emit(f'{type(error).__name__}: {error}')
