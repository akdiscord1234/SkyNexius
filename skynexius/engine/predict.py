"""Public prediction API.

Thin re-export so callers (UI, CLI, tests) do not import the model package
internals: ``from skynexius.engine.predict import get_model, model_choices``.
"""

from __future__ import annotations

from .models import (MODEL_ORDER, MODELS, Prediction, Predictor, get_model,
                     model_choices)

__all__ = ['MODEL_ORDER', 'MODELS', 'Prediction', 'Predictor', 'get_model',
           'model_choices']
