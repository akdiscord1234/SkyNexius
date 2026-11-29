"""Prediction models and their registry.

Phase 1 ships three models; the scikit-learn model joins the registry in
Phase 3 (``skynexius.engine.models.ml``) and is imported lazily so that the
engine itself never depends on scikit-learn.
"""

from __future__ import annotations

from .base import Prediction, Predictor
from .baselines import FCFSPredictor, RulesPredictor
from .ml import MLPredictor
from .physics import PhysicsPredictor

#: Model instances by their stable name.
MODELS = {
    PhysicsPredictor.name: PhysicsPredictor(),
    RulesPredictor.name: RulesPredictor(),
    FCFSPredictor.name: FCFSPredictor(),
    MLPredictor.name: MLPredictor(),
}

#: Order used by the UI and the report (best-known model first).
MODEL_ORDER = (PhysicsPredictor.name, RulesPredictor.name,
               FCFSPredictor.name, MLPredictor.name)


def get_model(name: str) -> Predictor:
    """Return a model by name; unknown names raise a clear error."""
    try:
        return MODELS[name]
    except KeyError:
        raise KeyError(f'unknown predictor {name!r}; known: {MODEL_ORDER}') \
            from None


def model_choices() -> list[tuple[str, str]]:
    """(name, label) pairs for the model multi-select."""
    return [(name, MODELS[name].label) for name in MODEL_ORDER]


__all__ = ['Prediction', 'Predictor', 'MODELS', 'MODEL_ORDER', 'get_model',
           'model_choices']
