"""Predictor interface: one model, one time-to-threshold estimate.

Every model in the Model Testing tab implements this protocol so the rest of
the pipeline is model-agnostic. A model returns an absolute time at the runway
threshold and its 1-sigma uncertainty, in seconds, or ``None`` when the aircraft
is not landing (a departure).

Models must be deterministic for a given input: no wall clock, no randomness
outside a seeded generator passed in the constructor.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from .. import config as cfg
from ..airport import PatternGeometry
from ..types import Track


@dataclass(frozen=True)
class Prediction:
    """Predicted threshold crossing time, absolute engine clock [s]."""

    eta_s: float | None = None
    sigma_s: float | None = None

    @property
    def ok(self) -> bool:
        return self.eta_s is not None and self.sigma_s is not None


@runtime_checkable
class Predictor(Protocol):
    """Interface of every ETA model."""

    #: Stable identifier used in settings, the database and the report.
    name: str
    #: Human label for the UI.
    label: str
    #: One-line description shown in the report header.
    description: str

    def predict(self, track: Track, geometry: PatternGeometry,
                settings: cfg.EngineSettings, now_s: float) -> Prediction:
        """Predict the threshold time of ``track`` at ``now_s``."""
