"""Persist :class:`~skynexius.engine.config.EngineSettings` between sessions.

This module lives **outside** ``engine/`` on purpose: the engine never reads a
file and never knows that a settings file exists. A saved file is only a set of
overrides on top of the documented defaults in ``engine/config.py``, which stay
the single source of truth.

Two rules keep the file honest:

* Only names that exist on ``EngineSettings`` are applied. A hand-edited or
  stale file cannot invent a tunable, and a typo is reported instead of silently
  ignored.
* Only values that differ from the defaults are written. The file stays small
  and a future change to a default takes effect unless the user deliberately
  overrode it.
"""

from __future__ import annotations

import json
from dataclasses import asdict, fields
from pathlib import Path
from typing import Any

from .engine import config as cfg

#: Default location: ``data/settings.json`` beside the SQLite database.
DEFAULT_PATH = Path(__file__).resolve().parents[1] / 'data' / 'settings.json'

#: Field names of ``EngineSettings``, the only keys a file may contain.
FIELD_NAMES = tuple(item.name for item in fields(cfg.EngineSettings))


def path_for(path: str | Path | None = None) -> Path:
    """Resolve a settings path, falling back to :data:`DEFAULT_PATH`."""
    return Path(path) if path is not None else DEFAULT_PATH


def settings_dict(settings: cfg.EngineSettings | None = None) -> dict[str, Any]:
    """Every tunable as a plain JSON-compatible dict."""
    return asdict(settings if settings is not None else cfg.EngineSettings())


def overrides_of(settings: cfg.EngineSettings) -> dict[str, Any]:
    """Only the values that differ from the documented defaults."""
    default = settings_dict(cfg.EngineSettings())
    current = settings_dict(settings)
    return {name: value for name, value in current.items()
            if value != default[name]}


def apply_overrides(overrides: dict[str, Any] | None) -> cfg.EngineSettings:
    """Build settings from defaults plus ``overrides``.

    Raises ``ValueError`` for a key that is not a tunable, so a typo in a saved
    file is reported rather than silently dropped.
    """
    base = settings_dict(cfg.EngineSettings())
    unknown = sorted(set(overrides or {}) - set(FIELD_NAMES))
    if unknown:
        raise ValueError(f'unknown setting(s): {", ".join(unknown)}')
    base.update(overrides or {})
    return cfg.EngineSettings(**base)


def load_overrides(path: str | Path | None = None) -> dict[str, Any]:
    """Read the saved overrides, or an empty dict when no file exists."""
    target = path_for(path)
    if not target.exists():
        return {}
    with target.open('r', encoding='utf-8') as handle:
        payload = json.load(handle)
    if not isinstance(payload, dict):
        raise ValueError(f'{target} must contain a JSON object')
    return payload


def load_settings(path: str | Path | None = None) -> cfg.EngineSettings:
    """Defaults plus whatever the user saved."""
    return apply_overrides(load_overrides(path))


def save_settings(settings: cfg.EngineSettings,
                  path: str | Path | None = None) -> Path:
    """Write only the overridden values; return the file path."""
    target = path_for(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = overrides_of(settings)
    with target.open('w', encoding='utf-8') as handle:
        json.dump(payload, handle, indent=2, sort_keys=True)
        handle.write('\n')
    return target


def clear_settings(path: str | Path | None = None) -> Path:
    """Delete the saved file, restoring the documented defaults."""
    target = path_for(path)
    if target.exists():
        target.unlink()
    return target
