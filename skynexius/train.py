"""Train the GBM from saved runs, with a strict dataset-group split.

Labels come from ``truth_landings`` (the observed landings), never from the
engine's inferred landings; features come from :mod:`skynexius.engine.features`
and contain nothing about the future. Runs are grouped by dataset hash (one
file = one group, i.e. a whole day for TrajAir), so frames from the same run or
the same dataset can never appear on both sides of the split.

Thin data is refused: no artifact is written and the caller gets
:class:`InsufficientTrainingData` instead of a number.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from . import __version__
from .engine import config as cfg
from .engine.airport import PatternGeometry
from .engine.features import FEATURE_NAMES, build_features
from .engine.types import Snapshot
from .storage import Database

#: Refuse to train below these limits (documented placeholders).
MIN_SAMPLES = 200
MIN_GROUPS = 2
HOLDOUT_FRACTION = 0.3


class InsufficientTrainingData(RuntimeError):
    """Raised instead of training (and writing) a model on thin data."""


@dataclass(frozen=True)
class Sample:
    """One supervised example: features plus the observed time to threshold."""

    features: tuple[float, ...]
    physics_s: float
    true_s: float
    group: str

    @property
    def log_ratio(self) -> float:
        return math.log(self.true_s / self.physics_s)


def samples_from_database(db: Database) -> list[Sample]:
    """Build supervised samples from every scored run in the database."""
    samples: list[Sample] = []
    for run in db.runs(limit=500):
        if run['status'] != 'ok':
            continue
        truth = db.truth_landings(run['id'])
        if len(truth) < 2:
            continue
        group = run['dataset_hash'] or f"run:{run['id']}"
        try:
            settings = cfg.EngineSettings(**json.loads(run['settings_json']))
        except (TypeError, ValueError, json.JSONDecodeError):
            settings = cfg.EngineSettings()
        geometry = PatternGeometry(cfg.get_airport(), settings)
        for payload in db.frames(run['id']):
            snapshot = Snapshot.from_dict(payload)
            for track in snapshot.tracks:
                if track.is_ghost or track.eta_s is None:
                    continue
                landing = truth.get(track.callsign)
                if landing is None:
                    continue
                physics_s = track.eta_s - snapshot.t_s
                true_s = landing - snapshot.t_s
                if physics_s <= 1.0 or true_s <= 1.0:
                    continue
                samples.append(Sample(
                    features=tuple(build_features(track, geometry)),
                    physics_s=float(physics_s), true_s=float(true_s),
                    group=group))
    return samples


def split_groups(samples: list[Sample], seed: int = 0,
                 holdout: float = HOLDOUT_FRACTION):
    """Split by whole dataset group; returns train, test, group names."""
    groups = sorted({sample.group for sample in samples})
    if len(groups) < MIN_GROUPS:
        raise InsufficientTrainingData(
            f'{len(groups)} dataset group(s); need at least {MIN_GROUPS}')
    rng = np.random.default_rng(seed)
    order = [str(group) for group in rng.permutation(groups)]
    held = max(1, int(round(len(groups) * holdout)))
    held = min(held, len(groups) - 1)          # keep one training group
    test_groups = set(order[:held])
    train_groups = set(order[held:])
    train = [sample for sample in samples if sample.group in train_groups]
    test = [sample for sample in samples if sample.group in test_groups]
    if not train or not test:
        raise InsufficientTrainingData('split left an empty side')
    return train, test, sorted(train_groups), sorted(test_groups)


def train_model(db_path, artifact_path, seed: int = 0,
                holdout: float = HOLDOUT_FRACTION,
                min_samples: int = MIN_SAMPLES) -> dict:
    """Train, evaluate on held-out groups, save the artifact, return provenance."""
    with Database(db_path) as database:
        samples = samples_from_database(database)
    if len(samples) < min_samples:
        raise InsufficientTrainingData(
            f'{len(samples)} sample(s); need at least {min_samples}')
    train, test, train_groups, test_groups = split_groups(samples, seed,
                                                          holdout)
    if set(train_groups) & set(test_groups):       # defensive, never expected
        raise InsufficientTrainingData('group split overlaps')

    import sklearn
    from sklearn.ensemble import GradientBoostingRegressor

    model = GradientBoostingRegressor(
        n_estimators=200, max_depth=2, learning_rate=0.05, subsample=0.8,
        random_state=seed)
    x_train = [list(sample.features) for sample in train]
    y_train = np.array([sample.log_ratio for sample in train])
    model.fit(x_train, y_train)
    residual_sigma = float(np.std(y_train - model.predict(x_train)))

    physics_errors, ml_errors = [], []
    for sample in test:
        predicted = float(model.predict([list(sample.features)])[0])
        physics_errors.append(abs(sample.true_s - sample.physics_s))
        ml_errors.append(
            abs(sample.true_s - sample.physics_s * math.exp(predicted)))
    mae_physics = float(np.mean(physics_errors))
    mae_ml = float(np.mean(ml_errors))
    improvement = (100.0 * (mae_physics - mae_ml) / mae_physics
                   if mae_physics > 0 else 0.0)

    provenance = {
        'engine_version': __version__,
        'sklearn_version': sklearn.__version__,
        'seed': int(seed),
        'samples': len(samples),
        'train_samples': len(train),
        'test_samples': len(test),
        'train_groups': train_groups,
        'test_groups': test_groups,
        'holdout_fraction': float(holdout),
        'mae_physics_s': round(mae_physics, 3),
        'mae_ml_s': round(mae_ml, 3),
        'improvement_pct': round(improvement, 2),
        'residual_sigma': round(residual_sigma, 4),
        'feature_names': list(FEATURE_NAMES),
        'trained_utc': datetime.now(timezone.utc).isoformat(timespec='seconds'),
    }

    target = Path(artifact_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    import joblib
    joblib.dump({'model': model, 'feature_names': list(FEATURE_NAMES),
                 'residual_sigma': residual_sigma, 'provenance': provenance},
                target)
    target.with_suffix('.json').write_text(
        json.dumps(provenance, indent=2), encoding='utf-8')
    return provenance
