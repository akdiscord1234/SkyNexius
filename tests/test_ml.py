"""GBM checks: features, group split, refusal, held-out evaluation, predictor.

Run:  python tests/test_ml.py
"""

from __future__ import annotations

import math
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from harness import Checker                                     # noqa: E402
from skynexius.engine import config as cfg                      # noqa: E402
from skynexius.engine.airport import PatternGeometry            # noqa: E402
from skynexius.engine.features import FEATURE_NAMES, build_features  # noqa: E402
from skynexius.engine.metrics import RunRecord, TruthView       # noqa: E402
from skynexius.engine.models.ml import MLPredictor              # noqa: E402
from skynexius.train import (InsufficientTrainingData, Sample,  # noqa: E402
                            split_groups, train_model)
from skynexius.engine.types import (FINAL, OrderEntry, Snapshot,  # noqa: E402
                                    Track)
from skynexius.storage import Database                          # noqa: E402

AIRPORT = cfg.get_airport()
SETTINGS = cfg.EngineSettings()
GEOMETRY = PatternGeometry(AIRPORT, SETTINGS)
LAT, LON = GEOMETRY.to_latlon((-GEOMETRY.u[0] * 0.5, -GEOMETRY.u[1] * 0.5))


def track(name: str, t_s: float, eta_s: float) -> Track:
    return Track(name, name, False, LAT, LON, GEOMETRY.elevation_ft + 200.0,
                 70.0, GEOMETRY.heading_deg, -300.0, 0.05, 0.0, float(t_s),
                 leg=FINAL, leg_confidence=1.0, eta_s=eta_s,
                 eta_sigma_s=5.0)


def record(group: str, frames: int = 40) -> RunRecord:
    snapshots = []
    for t_s in range(frames):
        tracks = (track('N1', t_s, t_s + 60.0), track('N2', t_s, t_s + 61.0))
        order = (OrderEntry(1, 'N1', 'N1', t_s + 60.0, 5.0, 0.9),
                 OrderEntry(2, 'N2', 'N2', t_s + 61.0, 5.0, 0.9))
        snapshots.append(Snapshot(t_s=float(t_s), tracks=tracks, order=order))
    return RunRecord(frames=snapshots,
                     truth=TruthView({'N1': 100.0, 'N2': 101.0}),
                     seed=0, source_kind='TEST', source_name='synthetic',
                     dataset_hash=group, model='physics')


def main() -> int:
    checker = Checker('GBM')
    check = checker.check

    sample_track = track('X', 10.0, 70.0)
    features = build_features(sample_track, GEOMETRY)
    check('the feature vector matches its published names',
          len(features) == len(FEATURE_NAMES) == 14,
          f'-> {len(features)}')
    check('features are deterministic',
          build_features(sample_track, GEOMETRY) == features)
    check('the distance feature matches the track',
          abs(features[FEATURE_NAMES.index('distance_nm')] - 0.5) < 1e-6)
    check('the leg is one-hot encoded',
          features[FEATURE_NAMES.index('leg_final')] == 1.0
          and features[FEATURE_NAMES.index('leg_entry')] == 0.0)
    check('a measured track is not flagged as a ghost',
          features[FEATURE_NAMES.index('is_ghost')] == 0.0)

    one_group = [Sample(tuple(features), 60.0, 70.0, 'g1') for _ in range(300)]
    try:
        split_groups(one_group, seed=0)
        refused = False
    except InsufficientTrainingData:
        refused = True
    check('a single dataset group is refused', refused)

    mixed = [Sample(tuple(features), 60.0, 60.0 + index % 10, f'g{index % 3}')
             for index in range(300)]
    train, test, train_groups, test_groups = split_groups(mixed, seed=1)
    check('the split keeps dataset groups apart',
          not (set(train_groups) & set(test_groups)))
    check('every sample lands on exactly one side',
          len(train) + len(test) == len(mixed))

    with tempfile.TemporaryDirectory() as folder:
        folder = Path(folder)
        db_path = folder / 'runs.sqlite3'
        with Database(db_path) as database:
            for group in ('g1', 'g2', 'g3'):
                database.save_run(record(group), frame_interval_s=1.0)

        thin_path = folder / 'thin.sqlite3'
        with Database(thin_path) as database:
            database.save_run(record('only'), frame_interval_s=1.0)
        thin_artifact = folder / 'thin.joblib'
        try:
            train_model(thin_path, thin_artifact, min_samples=1)
            refused = False
        except InsufficientTrainingData:
            refused = True
        check('training refuses one group and writes nothing',
              refused and not thin_artifact.exists())

        artifact = folder / 'model.joblib'
        provenance = train_model(db_path, artifact, seed=0, holdout=0.34)
        check('training uses every stored sample',
              provenance['samples'] == 240
              and provenance['train_samples'] + provenance['test_samples']
              == 240, f"-> {provenance['samples']} samples")
        check('held-out groups do not overlap training groups',
              not (set(provenance['train_groups'])
                   & set(provenance['test_groups'])),
              f"-> {provenance['train_groups']} / "
              f"{provenance['test_groups']}")
        check('the provenance records the scikit-learn version and features',
              provenance['sklearn_version'].startswith('1.')
              and provenance['feature_names'] == list(FEATURE_NAMES))
        check('the held-out comparison records both models',
              isinstance(provenance['mae_physics_s'], float)
              and isinstance(provenance['mae_ml_s'], float),
              f"-> physics {provenance['mae_physics_s']} vs "
              f"ml {provenance['mae_ml_s']}")
        check('the artifact and its provenance file are written',
              artifact.exists() and artifact.with_suffix('.json').exists())

        second = folder / 'model2.joblib'
        again = train_model(db_path, second, seed=0, holdout=0.34)
        check('training is reproducible for the same seed',
              again['mae_ml_s'] == provenance['mae_ml_s']
              and again['train_groups'] == provenance['train_groups'])

        predictor = MLPredictor(artifact)
        check('the predictor finds its artifact', predictor.available())
        probe = track('P', 10.0, 70.0)
        first = predictor.predict(probe, GEOMETRY, SETTINGS, 10.0)
        repeat = predictor.predict(probe, GEOMETRY, SETTINGS, 10.0)
        check('the predictor returns a finite ETA and sigma',
              first.ok and math.isfinite(first.eta_s) and first.eta_s > 10.0
              and first.sigma_s > 0.0)
        check('the predictor is deterministic',
              first.eta_s == repeat.eta_s
              and first.sigma_s == repeat.sigma_s)

        missing = MLPredictor(folder / 'nope.joblib')
        check('a missing artifact is reported as unavailable',
              missing.available() is False)
        try:
            missing.predict(probe, GEOMETRY, SETTINGS, 10.0)
            raised = False
        except FileNotFoundError:
            raised = True
        check('predicting without a trained model raises a clear error',
              raised)

    return checker.finish()


if __name__ == '__main__':
    sys.exit(main())
