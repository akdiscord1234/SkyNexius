"""Persistence: every chart and statistic reads saved runs, never the engine.

`Database.save_run()` writes one finished run with its provenance (seed,
settings hash, dataset hash, engine version) and the scored metrics.
`Database.report()` returns only what was stored, so a report can always be
traced to the run that produced it.

With no rows, callers must show "No data yet - run Model Testing"; nothing in
this package invents a value.
"""

from . import queries
from .db import DEFAULT_DB, Database
from .export import report_csv
from .schema import SCHEMA_VERSION

__all__ = ['Database', 'DEFAULT_DB', 'SCHEMA_VERSION', 'report_csv',
           'queries']
