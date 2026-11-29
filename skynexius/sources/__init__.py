"""Sources package: everything that turns the outside world into observations.

* :mod:`skynexius.sources.trajair` - recorded trajectory replay,
* :mod:`skynexius.sources.sim_source` - pattern simulation through a sensor
  model,
* :mod:`skynexius.sources.live_receiver` - readsb/dump978 receive-only stub.

A source is the only place where ground truth exists (the simulation knows
where its aircraft are; a dataset file contains the rest of the flight). The
sensor model is what removes that advantage before the engine sees anything.
"""

from .datasets import DatasetChoice, DatasetFile, available_datasets
from .trajair import Sample, TrajAirReplay, load_trajectories, truth_from_samples

__all__ = ['DatasetChoice', 'DatasetFile', 'Sample', 'TrajAirReplay',
           'available_datasets', 'load_trajectories', 'truth_from_samples']
