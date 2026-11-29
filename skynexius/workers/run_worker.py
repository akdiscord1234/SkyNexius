"""Model Testing worker: one experiment, from source to a saved run.

Runs off the UI thread, emits progress, and stores the finished run through
``Database.save_run()`` (which is transactional). A cancelled or failed run is
never saved: a half experiment must not become a row that later charts read.
"""

from __future__ import annotations

from typing import Callable

from PyQt6.QtCore import QThread, pyqtSignal

from ..engine import Engine
from ..engine import config as cfg
from ..engine.metrics import RunRecord
from ..engine.source import TrafficSource
from ..storage import Database


class ModelTestWorker(QThread):
    """Run one source through the engine and save the scored result."""

    progress = pyqtSignal(int, int)      # simulated seconds, total
    status = pyqtSignal(str)             # running | finished | cancelled
    run_saved = pyqtSignal(int)          # run id in the database
    failed = pyqtSignal(str)

    def __init__(self, source: TrafficSource, truth, db_path,
                 airport: cfg.AirportSpec | None = None,
                 settings: cfg.EngineSettings | None = None,
                 seed: int = 0, model: str = 'physics',
                 step_s: float = 1.0, max_duration_s: float | None = None,
                 frame_interval_s: float = 2.0, git_commit: str = '',
                 progress_every_s: int = 30, parent=None) -> None:
        super().__init__(parent)
        self.source = source
        self.truth = truth
        self.db_path = db_path
        self.airport = airport or cfg.get_airport()
        self.settings = settings or cfg.EngineSettings()
        self.seed = int(seed)
        self.model = model
        self.step_s = float(step_s)
        self.max_duration_s = max_duration_s
        self.frame_interval_s = float(frame_interval_s)
        self.git_commit = git_commit
        self.progress_every_s = max(1, int(progress_every_s))
        self.run_id: int | None = None
        self._stop = False

    # ------------------------------------------------------------------
    def request_stop(self) -> None:
        self._stop = True

    def _resolve_truth(self):
        """Truth for scoring, resolved **after** the run.

        ``truth`` may be a :class:`TruthView`, ``None`` or a callable. The
        callable form exists for the simulation, whose landing times only exist
        once the run has finished; resolving it later keeps truth out of the
        engine's input path.
        """
        if callable(self.truth):
            return self.truth()
        return self.truth

    def run(self) -> None:
        engine = Engine(self.airport, self.settings, seed=self.seed,
                        primary_model=self.model)
        end_s = (self.max_duration_s if self.max_duration_s is not None
                 else self.source.meta.end_s)
        total = int(end_s) if end_s is not None else 0
        next_progress = 0.0
        frames = []
        t_s = 0.0
        self.status.emit('running')
        try:
            self.source.start()
            while not self._stop:
                if end_s is not None and t_s > end_s:
                    break
                frames.append(engine.update(
                    t_s, self.source.observations(t_s)))
                if t_s >= next_progress:
                    self.progress.emit(int(t_s), total)
                    next_progress = int(t_s) + self.progress_every_s
                if self.source.finished:
                    break
                t_s += self.step_s
            if self._stop:
                self.status.emit('cancelled')
                return
            meta = self.source.meta
            record = RunRecord(
                frames=frames, truth=self._resolve_truth(), settings=self.settings,
                seed=self.seed, source_kind=meta.kind, source_name=meta.name,
                dataset_path=meta.path, dataset_hash=meta.dataset_hash,
                model=self.model)
            with Database(self.db_path) as database:
                run_id = database.save_run(
                    record, frame_interval_s=self.frame_interval_s,
                    git_commit=self.git_commit,
                    notes={'worker': 'model-test'})
            self.run_id = run_id
            self.run_saved.emit(run_id)
            self.status.emit('finished')
        except Exception as error:        # reported to the UI, never swallowed
            self.failed.emit(f'{type(error).__name__}: {error}')
        finally:
            self.source.stop()
