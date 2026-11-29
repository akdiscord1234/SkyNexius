"""Adoption A/B simulation checks: determinism, monotonicity, storage round-trip.

Run: python tests/test_adoption.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from harness import Checker                                     # noqa: E402
from skynexius.adoption import (ADOPTION_LEVELS, run_adoption,   # noqa: E402
                                save_adoption, simulate_level)
from skynexius.engine import config as cfg                      # noqa: E402
from skynexius.storage import Database, queries                 # noqa: E402


def main() -> int:
    checker = Checker('ADOPTION')
    settings = cfg.EngineSettings()

    first = run_adoption(seed=7, arrivals=120, settings=settings)
    second = run_adoption(seed=7, arrivals=120, settings=settings)
    checker.check('the same seed reproduces the same results', first == second)
    checker.check('every requested adoption level is simulated',
                  [row['adoption'] for row in first] == list(ADOPTION_LEVELS),
                  str([row['adoption'] for row in first]))
    checker.check('every level simulates the same arrivals',
                  all(row['arrivals'] == 120 for row in first))
    checker.check('assisted aircraft scale with adoption',
                  [row['assisted'] for row in first]
                  == sorted(row['assisted'] for row in first),
                  str([row['assisted'] for row in first]))
    checker.check('nobody is assisted at adoption 0',
                  first[0]['assisted'] == 0, str(first[0]))
    checker.check('everybody is assisted at adoption 1',
                  first[-1]['assisted'] == 120, str(first[-1]))
    checker.check('conflicts never increase with adoption',
                  all(later['conflicts'] <= earlier['conflicts']
                      for earlier, later in zip(first, first[1:])),
                  str([row['conflicts'] for row in first]))
    checker.check('adoption reduces conflicts',
                  first[-1]['conflicts'] < first[0]['conflicts'],
                  f"{first[0]['conflicts']} -> {first[-1]['conflicts']}")
    checker.check('each level reports its mean and minimum gap',
                  all('mean_gap_s' in row and 'min_gap_s' in row
                      for row in first))
    checker.check('the threshold is the engine minimum gap',
                  all(row['threshold_s'] == settings.min_gap_s for row in first))

    single = simulate_level(0.5, seed=3, arrivals=40, settings=settings)
    checker.check('a single level is reproducible',
                  single == simulate_level(0.5, seed=3, arrivals=40,
                                           settings=settings))
    checker.check('a different seed changes the sample',
                  single != simulate_level(0.5, seed=4, arrivals=40,
                                           settings=settings))

    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / 'adoption.sqlite3'
        with Database(path) as db:
            checker.check('no adoption run means no adoption levels',
                          queries.adoption_levels(db) == [])
            run_id = save_adoption(db, first, seed=7, settings=settings)
            checker.check('the adoption run is saved', run_id >= 1)
            stored = queries.adoption_levels(db)
            checker.check('the stored levels round-trip',
                          len(stored) == len(first)
                          and [row['adoption'] for row in stored]
                          == [row['adoption'] for row in first],
                          str(stored))
            checker.check('the stored conflicts match the simulation',
                          [row['conflicts'] for row in stored]
                          == [row['conflicts'] for row in first])
            run = db.run(run_id)
            checker.check('the run is labelled as an adoption simulation',
                          'adoption' in (run['notes_json'] or ''),
                          run['notes_json'])
            checker.check('the adoption run has no truth status',
                          run['status'] == 'no_truth', run['status'])

    return checker.finish()


if __name__ == '__main__':
    raise SystemExit(main())
