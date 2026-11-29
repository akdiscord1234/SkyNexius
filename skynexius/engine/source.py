"""The only input interface of the engine.

A traffic source produces :class:`Observation` records. It has no way to reach
the engine internals, no ground truth, and no transmit path. Implementations:

* :class:`skynexius.sources.trajair.TrajAirReplay` - recorded CSV trajectories,
* :class:`skynexius.sources.sim_source.SimSource` - pattern simulation passed
  through a sensor model,
* :class:`skynexius.sources.live_receiver.LiveReceiver` - readsb/dump978 stub
  (receive only).

The clock is the source's own: ``observations(now_s)`` returns everything that
arrived since the previous call, with ``received_at_s`` relative to the first
sample. The engine never looks at a wall clock, which keeps runs reproducible.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol, Sequence, runtime_checkable

from .types import Observation


@dataclass(frozen=True)
class SourceMeta:
    """Provenance of a traffic source, saved with every run."""

    kind: str                       # 'REPLAY' | 'SIM' | 'SIM' | ...
    name: str
    #: Content hash of the dataset, when there is one ('' for a live source).
    dataset_hash: str = ''
    seed: int | None = None
    start_s: float = 0.0
    end_s: float | None = None
    path: str = ''
    notes: dict = field(default_factory=dict)


@runtime_checkable
class TrafficSource(Protocol):
    """Produces observations, one call per engine update."""

    meta: SourceMeta

    def start(self) -> None:
        """Prepare the source at its start time."""

    def observations(self, now_s: float) -> Sequence[Observation]:
        """Observations with ``received_at_s`` in ``(previous_now, now_s]``."""

    def stop(self) -> None:
        """Release resources."""

    @property
    def finished(self) -> bool:
        """True when the source has no more data to deliver."""
