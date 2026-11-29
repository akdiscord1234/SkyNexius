"""SQLite schema of saved SkyNexius runs (version 1).

One row in ``runs`` is one finished run. Everything else hangs off it by
``run_id`` with ``ON DELETE CASCADE``, so a run is either complete or absent.

* ``metrics`` is long-format (model, metric, value, unit) so adding a metric
  never needs a migration and a missing metric is simply a missing row.
* ``frames`` keeps a downsampled snapshot payload per saved time step; the
  Model Testing replay and the graphs read these, never the engine.
* ``landings``, ``alerts`` and ``aircraft`` are the aggregates the report and
  the per-aircraft table need.
"""

from __future__ import annotations

SCHEMA_VERSION = 2

DDL = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS runs (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    created_utc       TEXT    NOT NULL,
    engine_version    TEXT    NOT NULL,
    git_commit        TEXT    NOT NULL DEFAULT '',
    source_kind       TEXT    NOT NULL,
    source_name       TEXT    NOT NULL,
    dataset_path      TEXT    NOT NULL DEFAULT '',
    dataset_hash      TEXT    NOT NULL DEFAULT '',
    seed              INTEGER NOT NULL,
    settings_json     TEXT    NOT NULL,
    settings_hash     TEXT    NOT NULL,
    model             TEXT    NOT NULL,
    status            TEXT    NOT NULL,
    frame_interval_s  REAL    NOT NULL,
    started_s         REAL,
    ended_s           REAL,
    frames            INTEGER NOT NULL DEFAULT 0,
    hours             REAL,
    notes_json        TEXT    NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS metrics (
    run_id  INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    model   TEXT    NOT NULL DEFAULT '',
    metric  TEXT    NOT NULL,
    value   REAL    NOT NULL,
    unit    TEXT    NOT NULL DEFAULT '',
    n       INTEGER,
    PRIMARY KEY (run_id, model, metric)
);

CREATE TABLE IF NOT EXISTS frames (
    run_id  INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    t_s     REAL    NOT NULL,
    payload TEXT    NOT NULL,
    PRIMARY KEY (run_id, t_s)
);

CREATE TABLE IF NOT EXISTS landings (
    run_id    INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    callsign  TEXT    NOT NULL,
    t_s       REAL    NOT NULL,
    PRIMARY KEY (run_id, callsign, t_s)
);

-- Observed landing times from the dataset (scoring truth). Kept apart from the
-- engine's inferred landings above: training labels must come from here, never
-- from the engine's own detections.
CREATE TABLE IF NOT EXISTS truth_landings (
    run_id    INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    callsign  TEXT    NOT NULL,
    t_s       REAL    NOT NULL,
    PRIMARY KEY (run_id, callsign)
);

CREATE TABLE IF NOT EXISTS alerts (
    run_id        INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    breakdown_id  TEXT    NOT NULL,
    kind          TEXT    NOT NULL,
    severity      TEXT    NOT NULL,
    first_t_s     REAL    NOT NULL,
    last_t_s      REAL    NOT NULL,
    aircraft      TEXT    NOT NULL,
    occurrences   INTEGER NOT NULL,
    PRIMARY KEY (run_id, breakdown_id)
);

CREATE TABLE IF NOT EXISTS aircraft (
    run_id       INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    callsign     TEXT    NOT NULL,
    first_seen_s REAL    NOT NULL,
    last_seen_s  REAL    NOT NULL,
    landings     INTEGER NOT NULL DEFAULT 0,
    min_rank     INTEGER,
    max_rank     INTEGER,
    PRIMARY KEY (run_id, callsign)
);

CREATE INDEX IF NOT EXISTS idx_metrics_run ON metrics(run_id);
CREATE INDEX IF NOT EXISTS idx_frames_run  ON frames(run_id, t_s);
CREATE INDEX IF NOT EXISTS idx_runs_created ON runs(created_utc);
"""
