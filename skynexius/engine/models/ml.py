"""Gradient-boosted ETA model: a learned correction of the physics ETA.

The model predicts ``log(true_time_to_threshold / physics_time_to_threshold)``,
so the physics predictor remains the baseline and the ML model only corrects
it. Loading scikit-learn/joblib is lazy: the rest of the engine never imports
them and works with no trained artifact.

Training is offline (``skynexius.cli train-ml``) and grouped by dataset, so the
model never sees the same flight in training and evaluation.
"""

from __future__ import annotations

import math
from pathlib import Path

from .. import config as cfg
from ..airport import PatternGeometry
from ..features import build_features
from ..types import Track
from .base import Prediction
from .physics import PhysicsPredictor

#: Default artifact location (gitignored: data/models/).
DEFAULT_ARTIFACT = (Path(__file__).resolve().parents[3]
                    / 'data' / 'models' / 'default.joblib')


class MLPredictor:
    """Physics ETA multiplied by the learned residual ratio."""

    name = 'ml'
    label = 'ML predictor (GBM)'
    description = ('gradient-boosted correction of the physics ETA, trained on '
                   'saved runs and split by dataset group')

    def __init__(self, artifact_path=None) -> None:
        self.path = Path(artifact_path) if artifact_path else DEFAULT_ARTIFACT
        self._artifact: dict | None = None
        self._physics = PhysicsPredictor()

    # ------------------------------------------------------------------
    def available(self) -> bool:
        """True when a trained artifact exists (checked on every call)."""
        return self.path.is_file()

    def _load(self) -> dict:
        if self._artifact is None:
            if not self.path.is_file():
                raise FileNotFoundError(
                    f'no trained model at {self.path}; run '
                    f'python -m skynexius.cli train-ml first')
            import joblib
            self._artifact = joblib.load(self.path)
        return self._artifact

    def predict(self, track: Track, geometry: PatternGeometry,
                settings: cfg.EngineSettings, now_s: float) -> Prediction:
        base = self._physics.predict(track, geometry, settings, now_s)
        if not base.ok:
            return base
        artifact = self._load()
        features = build_features(track, geometry)
        ratio = float(artifact['model'].predict([features])[0])
        duration_s = max(0.0, base.eta_s - now_s) * math.exp(ratio)
        residual_sigma = float(artifact.get('residual_sigma', 0.0))
        sigma_s = max(base.sigma_s, duration_s * residual_sigma)
        return Prediction(eta_s=now_s + duration_s, sigma_s=sigma_s)
