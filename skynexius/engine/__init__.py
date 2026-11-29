"""Decision engine of SkyNexius (no Qt, no BlueSky, no network).

Pipeline, one :meth:`skynexius.engine.pipeline.Engine.update` call at a time:

    Observations -> fusion (ADS-B + radio ghosts) -> leg classifier
                 -> time-to-threshold (mean, sigma) -> landing order with
                    pairwise confidence -> breakdown detector -> advisory text

The engine never reads simulation ground truth: its only input is the sequence
of observations it is given, and its output is a :class:`Snapshot`.
"""

from .pipeline import Engine
from .config import AirportSpec, EngineSettings, N57, get_airport

__all__ = ['Engine', 'AirportSpec', 'EngineSettings', 'N57', 'get_airport']
