"""Adoption A/B simulation: conflicts with and without advisory use.

This is a **simulation**, not observed traffic, and every place that shows it
labels it "simulation results". It models only the final-approach spacing
decision, using the project's own settings, and it lives outside ``engine/``
because it writes to SQLite (the same layering rule as ``train.py``).

Model (assumptions are recorded in ``docs/ASSUMPTIONS.md``):

* ``n`` arrivals are planned evenly at ``min_gap_s + buffer_s`` apart;
* each aircraft's actual threshold time is its plan plus a timing error drawn
  from a normal distribution whose sigma depends on whether the aircraft is
  assisted (smaller) or not (larger);
* an aircraft is assisted with probability equal to the adoption fraction, so
  adoption 0.0 means "nobody has the advisory" and 1.0 means "everybody does";
* a *conflict* is an adjacent pair whose actual threshold gap is below
  ``min_gap_s``; the count is per replicate.

The same planned times and the same standard-normal draws are reused at every
adoption level (paired design), so the comparison differs only by adoption.
"""

from __future__ import annotations

import random
import statistics

from .engine import config as cfg
from .engine.metrics import RunRecord
from .storage import Database

#: Adoption levels the specification asks for.
ADOPTION_LEVELS = (0.0, 0.25, 0.5, 0.75, 1.0)

#: Placeholder sigmas: how much worse an unassisted pilot's timing is.
SIGMA_UNASSISTED_S = 18.0
SIGMA_ASSISTED_S = 4.0

#: Planned buffer above the minimum gap, in seconds.
BUFFER_S = 15.0


def simulate_level(adoption: float, seed: int, arrivals: int = 120,
                   settings: cfg.EngineSettings | None = None,
                   sigma_unassisted_s: float = SIGMA_UNASSISTED_S,
                   sigma_assisted_s: float = SIGMA_ASSISTED_S,
                   buffer_s: float = BUFFER_S) -> dict:
    """One replicate of the spacing model at a given adoption fraction."""
    settings = settings or cfg.EngineSettings()
    min_gap_s = settings.min_gap_s
    draws = random.Random(seed)
    z = [draws.gauss(0.0, 1.0) for _ in range(arrivals)]
    flags = random.Random(f'{seed}:{int(round(adoption * 100))}')
    assisted = [flags.random() < adoption for _ in range(arrivals)]
    times = []
    for index, value in enumerate(z):
        planned = index * (min_gap_s + buffer_s)
        sigma = sigma_assisted_s if assisted[index] else sigma_unassisted_s
        times.append(planned + sigma * value)
    times.sort()
    gaps = [later - earlier for earlier, later in zip(times, times[1:])]
    conflicts = sum(1 for gap in gaps if gap < min_gap_s)
    return {
        'adoption': adoption,
        'arrivals': arrivals,
        'assisted': sum(1 for flag in assisted if flag),
        'conflicts': conflicts,
        'mean_gap_s': round(statistics.fmean(gaps), 1) if gaps else 0.0,
        'min_gap_s': round(min(gaps), 1) if gaps else 0.0,
        'threshold_s': min_gap_s,
    }


def run_adoption(seed: int = 0, arrivals: int = 120,
                 settings: cfg.EngineSettings | None = None,
                 levels=ADOPTION_LEVELS) -> list[dict]:
    """Simulate every adoption level with the same seed (paired design)."""
    return [simulate_level(level, seed, arrivals, settings)
            for level in levels]


def save_adoption(db: Database, results: list[dict], seed: int = 0,
                  settings: cfg.EngineSettings | None = None,
                  git_commit: str = '') -> int:
    """Store one adoption run so the Statistics tab can read it back."""
    settings = settings or cfg.EngineSettings()
    record = RunRecord(settings=settings, seed=seed, source_kind='SIM',
                       source_name='adoption simulation')
    notes = {'run_kind': 'adoption', 'levels': results,
             'label': 'simulation results'}
    return db.save_run(record, frame_interval_s=2.0, git_commit=git_commit,
                       notes=notes)
