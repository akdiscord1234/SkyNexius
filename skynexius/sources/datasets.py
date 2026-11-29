"""Datasets a model test may run on: only files that actually exist.

The selector must never offer a dataset that is not there, so discovery loads
each candidate and drops anything unreadable. The pattern simulation is always
available (it needs no file).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .trajair import file_hash, load_trajectories

#: Repository root (skynexius/sources/datasets.py -> repo root).
ROOT = Path(__file__).resolve().parents[2]

#: Where recorded trajectories are looked for, in order.
DEFAULT_DIRECTORIES = (ROOT / 'data' / 'trajair', ROOT / 'data' / 'traces')


@dataclass(frozen=True)
class DatasetFile:
    """One readable trajectory file."""

    path: Path
    rows: int
    aircraft: int
    duration_s: float
    dataset_hash: str

    @property
    def label(self) -> str:
        return (f'{self.path.name} - {self.aircraft} aircraft, '
                f'{self.duration_s:.0f} s')


@dataclass(frozen=True)
class DatasetChoice:
    """One entry of the dataset selector."""

    label: str
    kind: str            # 'SIM' | 'REPLAY'
    path: str = ''


SIM_DATASET = DatasetChoice(label='Pattern simulation (no file)', kind='SIM')


def list_dataset_files(directories=None) -> list[DatasetFile]:
    """Readable trajectory files under the given directories, sorted by name."""
    found: list[DatasetFile] = []
    for directory in (directories if directories is not None
                      else DEFAULT_DIRECTORIES):
        directory = Path(directory)
        if not directory.is_dir():
            continue
        for path in sorted(directory.glob('*.csv')):
            try:
                samples = load_trajectories(path)
            except (OSError, ValueError):
                continue          # an unreadable file is not offered at all
            found.append(DatasetFile(
                path=path, rows=len(samples),
                aircraft=len({sample.callsign for sample in samples}),
                duration_s=samples[-1].time_s - samples[0].time_s,
                dataset_hash=file_hash(path)))
    return found


def available_datasets(directories=None) -> list[DatasetChoice]:
    """Selector entries: the simulation first, then every readable file."""
    choices = [SIM_DATASET]
    choices.extend(DatasetChoice(label=item.label, kind='REPLAY',
                                 path=str(item.path))
                   for item in list_dataset_files(directories))
    return choices
