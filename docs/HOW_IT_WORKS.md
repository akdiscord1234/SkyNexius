# SkyNexius — How the Program Works (Backend and Frontend)

**Applies to:** SkyNexius 0.2.0 (`ENGINE_VERSION = 0.2.0`, storage schema v2)

**Audience:** developers, reviewers and anyone extending the project

**Companion document:** `docs/CONTRACT.md` is the frozen interface; this guide
explains how the code implements it.

---

## 1. What the system is

SkyNexius is a receive-only, advisory-only traffic-awareness station for a
single non-towered field. It consumes **observations** (measured positions and
radio leg calls), fuses them into tracks, classifies each track into a pattern
leg, predicts a time-to-threshold with an uncertainty, ranks the aircraft into a
landing order with probabilities, detects order breakdowns, and emits advisory
text from fixed templates.

```
                    sources/ (the only place ground truth exists)
 recorded CSV ──► trajair.TrajAirReplay ─┐
 PatternSim   ──► sim_source.SimSource ──┼─► SensorModel ─► Observation stream
 live stub    ──► live_receiver.py ──────┘        (1 Hz)
                                                          │
                                                          ▼
                       workers.StreamWorker (QThread) ─► engine.Engine.update(now_s, obs)
                                                          │
             fusion ─► classifier ─► ETA model ─► order ─► breakdowns ─► advisories
                                                          │
                                                    Snapshot (immutable)
                                                          │
              ┌───────────────────────────────────────────┴───────────────┐
              ▼                                                           ▼
   ui/ Home tab, Pilot View, Advisory page            workers.ModelTestWorker
   (renders the Snapshot only)                                 │
                                                               ▼
                                                metrics.evaluate_run (after the run)
                                                               │
                                                               ▼
                                                storage.Database (SQLite, WAL)
                                                               │
                                                ui/StatsTab, ui/replay (queries only)
```

## 2. Layers, and the rules that keep them honest

| Layer | Package | May do | May never do |
|---|---|---|---|
| Decision logic | `skynexius/engine/` | Pure computation on `Observation`s | Import Qt, BlueSky, zmq or sockets; read truth; read a file; open a network socket |
| Traffic sources | `skynexius/sources/`, `skynexius/sim/` | Produce observations; know simulation truth | Hand truth to the engine |
| Threading | `skynexius/workers/` | Move a source through the engine off the UI thread; save finished runs | Paint; own business logic |
| Persistence | `skynexius/storage/` | Store/read finished runs and query them | Compute a metric |
| Presentation | `skynexius/ui/` | Render a `Snapshot`; read SQLite; write settings JSON | Compute an ETA, a metric or a source |
| Offline tools | `train.py`, `adoption.py`, `export.py`, `settings_store.py`, `cli.py` | Train, simulate, export, run headless, persist settings | Enter the engine's import path |

The rules are testable, not aspirational:

* `tests/test_engine_purity.py` walks every module in `engine/` and fails if a
  forbidden import appears, or if the pipeline gains a truth parameter.
* `tests/test_pipeline.py` checks determinism and that no truth leaks in.
* `tests/test_stats.py` performs an AST check that the statistics layer imports
  no engine module.

### 2.1 Contract invariants (from `docs/CONTRACT.md`)

1. `engine/**` imports no `PyQt6`, no `bluesky`, no `zmq`, no `socket`.
2. The engine receives **only** `(now_s, observations)`.
3. No transmit path exists; `TRANSMIT_SUPPORTED` is `False`.
4. Same seed + settings + observations ⇒ identical output at every stage.
5. Advisory text comes from fixed templates; seven phrases are forbidden.
6. Every numeric field carries its unit in the name (`_nm`, `_ft`, `_kt`, `_s`,
   `_deg`, `_fpm`, `*_sigma_*`).

## 3. Package map

```
skynexius/
  __init__.py          __version__ / ENGINE_VERSION
  engine/              decision logic (no Qt, no sockets, no files)
    types.py           Observation, Track, OrderEntry, PairConfidence,
                       Breakdown, Advisory, Snapshot, leg/severity constants
    config.py          AirportSpec (N57, KBTP) + EngineSettings (all tunables)
    geo.py             local (north, east) frame maths, segment distances
    airport.py         PatternGeometry: runway frame + standard left pattern
    source.py          TrafficSource protocol and SourceMeta provenance
    fusion.py          measured tracks, radio ghosts, association, decay,
                       one-identity-per-callsign resolution
    classifier.py      ENTRY/DOWNWIND/BASE/FINAL/UNKNOWN with hysteresis
    models/            physics.py, baselines.py (rules, fcfs), ml.py, registry
    order.py           Monte-Carlo ranks, pairwise probabilities, flips
    breakdown.py       spacing/order/runway/report alerts + hysteresis
    advisories.py      fixed templates, safe_token(), forbidden-word guard
    pipeline.py        Engine.update(now_s, observations) -> Snapshot
    metrics.py         truth derivation and scoring (after a run only)
    features.py        ML feature vector (operational only)
    predict.py         public re-export of the model registry
  sources/
    sensor.py          ADS-B coverage/noise/dropout, radio calls (truth -> obs)
    sim_source.py      PatternSim -> SensorModel -> observations, truth_landings
    trajair.py         CSV loader, raw TrajAir adapter, 1 Hz replay
    datasets.py        readable datasets for the Model Testing selector
    live_receiver.py   readsb/dump978 stub, receive-only (start() raises)
  sim/pattern_sim.py   deterministic left-hand pattern traffic
  workers/             StreamWorker (live view), ModelTestWorker (experiment)
  storage/             schema.py, db.py (save_run/report/frames), queries.py
  ui/                  PyQt6 window, tabs, map, order strip, alerts, replay
  settings_store.py    JSON overrides of EngineSettings (outside engine/)
  train.py             offline GBM training (writes data/models/*.joblib)
  adoption.py          offline adoption A/B simulation (labelled "simulation")
  export.py            CSV/PNG export of a stored report
  cli.py               headless: sim | replay | runs | report | train-ml | adopt
tests/                 plain check() scripts + run_all.py (no pytest required)
```

---

## 4. Backend: the engine pipeline

`Engine.update(now_s, observations)` in `engine/pipeline.py` is the whole
decision path. It is deterministic and takes one simulated second of
observations at a time.

### 4.1 Step 1 — landing suppression

For `landing_dedup_s` (300 s) after a callsign was inferred as landed, further
**measured** observations of that callsign are dropped so the rollout is not
counted as repeated touchdowns. Radio calls are *not* suppressed: a second
circuit is real and must reappear.

### 4.2 Step 2 — fusion (`engine/fusion.py`)

Input: `Observation`s. Output: `Track`s, some of them ghosts.

* A measured observation creates or updates a track with `sigma_nm` =
  `adsb_sigma_nm` (default 0.05 nm) and refreshes `last_seen_s`.
* A radio call carries a leg name and **no position** (`NaN` by contract). It
  either adds `leg_hint` to an existing track of that callsign, or creates a
  **ghost** track placed at the middle of the called leg with
  `sigma_nm = ghost_sigma_nm[leg]` (about 1 nm).
* `grow_sigma()` grows a ghost's uncertainty with time, so the map's dashed
  circle visibly widens until a measurement confirms it.
* A ghost is **promoted** to measured when a measurement of the same callsign
  falls inside `fusion_gate_sigma × ghost_sigma` (counter `merges`).
* Decay: measured tracks expire after `adsb_timeout_s`, ghosts after
  `ghost_ttl_s` (counter `expired`).
* **One identity, one track:** after expiry, tracks are grouped by callsign and
  reduced to one — measured beats ghost, then the freshest wins, then
  `track_id` breaks the tie. Dropped duplicates increment `identity_conflicts`,
  and a dropped ghost's leg call is transferred when the kept track has no newer
  hint. This is what stops the order from listing the same aircraft twice.
* Counters exposed in every snapshot: `measured`, `ghosts`, `merges`,
  `radio_updates`, `expired`, `identity_conflicts`.

### 4.3 Step 3 — leg classification (`engine/classifier.py`)

The classifier answers one question: which pattern leg is this track on? It uses
only observable quantities — position in the runway frame, track over ground,
altitude above the field, ground speed — plus the standard pattern geometry.

* Every leg is scored by `distance to the leg segment + 0.010 nm/deg × heading
  error`, against the leg's expected heading (ENTRY/DOWNWIND 180° off runway
  heading, BASE 90°, FINAL 0°).
* Confidence combines how close the best leg is and how far the runner-up is.
* **Hysteresis:** a new leg is accepted only after `leg_confirm_updates`
  (default 2) consecutive updates; a candidate below
  `leg_confirm_confidence` (0.5) is not counted at all, and the old label is
  kept with halved confidence.
* Shortcuts: on the ground ⇒ `UNKNOWN`; beyond `track_radius_nm` or 800 ft above
  pattern altitude ⇒ `UNKNOWN` (an overflight is not pattern traffic); low and
  close to the threshold ⇒ `FINAL` with 0.95 confidence.

### 4.4 Step 4 — ETA prediction (`engine/models/`)

Four models implement the same interface,
`predict(track, geometry, settings, now_s) -> Prediction(eta_s, sigma_s)`, and
are registered in `models/__init__.py` (`MODEL_ORDER` = physics, rules, fcfs,
ml).

**physics** (primary model and baseline):

* remaining path = the waypoints left along the *freshly classified* leg (the
  pipeline classifies first, then predicts, so the first update and every leg
  change are not one cycle stale);
* speed = current ground speed, replaced by the leg nominal below 20 kt and
  clamped to the pattern envelope (140 kt cap, `final_speed_kt` floor on final);
* on final above the approach speed, constant deceleration is assumed, so
  `t = 2·path / (v + v_final)`; set `model_final_deceleration=False` to get the
  older constant-speed numbers;
* 1-sigma combines position error, speed-forecast error, a relative path error
  (`eta_bias`), a distance term and a floor:
  `σ = sqrt(σ_pos² + σ_speed² + σ_path² + σ_dist²) + eta_floor_s`.

**rules** — leg priority (FINAL, BASE, DOWNWIND, ENTRY) plus a fixed penalty per
leg and distance/speed. The "pilot listening to CTAF calls" baseline.

**fcfs** — first come, first served: ETA = `first_seen_s` + one nominal circuit.
The no-sequencing reference.

**ml** — a gradient-boosted correction of the physics ETA. It predicts
`log(true_time / physics_time)` from the operational feature vector in
`engine/features.py` and multiplies the physics duration by `exp(ratio)`.
`scikit-learn`/`joblib` are imported lazily; with no artifact it raises a clear
`FileNotFoundError` and the UI keeps its checkbox disabled.

### 4.5 Step 5 — landing order (`engine/order.py`)

The order is computed by Monte-Carlo, because "number 2" is meaningless unless
the gap is larger than the uncertainty.

1. Take every track with an ETA (not `DEPARTURE`), de-duplicate by callsign, sort
   by mean ETA, cap at `max_order_aircraft` (20).
2. Draw `mc_draws` (2000) samples per aircraft from `Normal(eta, sigma)`, using a
   generator reseeded from the run seed on **every** update, so a saved run is
   reproducible.
3. Sort each draw ⇒ a rank distribution. Report the mean-ETA order, each
   aircraft's probability of landing exactly at its rank (`confidence`) and
   `P(A before B)` for every pair.
4. `flips` = Kendall distance from the previous update's order (pairwise order
   changes, so one adjacent swap counts as one).
5. `exact_probability` = probability that the whole predicted order is right.

### 4.6 Step 6 — breakdown detection (`engine/breakdown.py`)

Four kinds, all visible from observations alone:

| Kind | Raised when | Severity |
|---|---|---|
| `spacing` | predicted gap at the threshold < `min_gap_s + warn_margin_s` | `warning` below `min_gap_s`, else `caution` |
| `order` | `P(A before B)` for an adjacent pair < `order_probability_min` (0.75) | `info` |
| `runway` | the first predicted arrival is earlier than `runway_free_at_s` | `warning` |
| `report` | the radio says one pattern leg and the track geometry says another | `caution` |

Hysteresis is mandatory at 1 Hz: an alert becomes **active** after
`escalate_updates` (2) consistent updates and stays active — even while its
severity drops — until it has had no supporting candidate for
`deescalate_updates` (10) consecutive updates. A severity change in either
direction also needs `escalate_updates` consistent updates.
`warning_cooldown_s` (30 s) only suppresses *re-notification*, never presence.
Every alert keeps a stable `breakdown_id` for its `(kind, aircraft)` pair so the
UI can acknowledge or snooze it.

### 4.7 Step 7 — advisories (`engine/advisories.py`)

* Order advisories for the first `advisory_limit` (4) aircraft:
  `{acid}: predicted number {rank} to land` or
  `{acid}: predicted number {rank} behind {leader}`.
* One advisory per breakdown, built from the same fixed template table.
* `safe_token()` upper-cases a callsign, keeps only `A-Z 0-9 -` and strips the
  forbidden phrases, so no outside string can inject punctuation or a banned
  word.
* `guard()` rejects any produced text containing `cleared`, `follow`, `extend`,
  `number one`, `you must`, `hold` or `turn`; a template that could produce one
  raises instead of shipping it.

### 4.8 Step 8 — landing inference (`pipeline._infer_landings`)

This is **not** truth: the engine only knows what a receiver sees. A track
within `landing_radius_nm` (0.25 nm) of the threshold that is either on the
ground or low on `FINAL` (≤ `landing_height_ft`, 400 ft AGL) counts as a
landing. Two independent tests exist because a feed can fail either one: a
receiver reporting `on_ground` near the threshold, or a feed that freezes
altitude at touchdown. The runway is then marked occupied for
`runway_occupancy_s` (35 s) and the track is removed from the store and the
classifier.

### 4.9 Step 9 — the snapshot

```python
Snapshot(t_s, tracks, order, pairs, breakdowns, advisories, landings,
         runway_free_at_s, counters)      # .to_dict() is JSON-ready
```

Counters merge the track store's counters with the engine's `updates`,
`landings`, `order_flips` and `breakdowns`. The snapshot is immutable and is the
only thing the UI ever receives.

---

## 5. Backend: where observations come from

### 5.1 The source interface (`engine/source.py`)

```python
class TrafficSource(Protocol):
    meta: SourceMeta
    def start(self) -> None
    def observations(self, now_s: float) -> Sequence[Observation]
    def stop(self) -> None
    @property
    def finished(self) -> bool
```

`observations(now)` returns everything in `(previous_now, now]`. The clock
belongs to the source, never the wall clock, which is what makes a replay
reproducible. `SourceMeta` carries `kind`, `name`, `dataset_hash`, `seed`,
`start_s`, `end_s`, `path` and free-form `notes` for provenance.

### 5.2 Sensor model (`sources/sensor.py`) — the honesty boundary

The simulation knows exactly where every aircraft is; a receiver does not. The
sensor model is the single place where that advantage is removed:

* only `adsb_fraction` (default 0.5) of aircraft appear as measured tracks;
* positions carry Gaussian noise (`position_sigma_nm` 0.05, altitude 25 ft,
  speed 2 kt, track 2°);
* each ADS-B update is dropped with `dropout_probability` (0.05);
* `silent_fraction` (0.10) of aircraft never transmit on the radio;
* a leg call is made with `radio_call_probability` (0.85), and two calls closer
  than `step_on_window_s` (3 s) cancel each other ("stepped on");
* a radio observation has **`NaN` coordinates on purpose**, so no downstream
  code can accidentally consume truth.

All randomness comes from a seeded generator. `is_observable()` only *reads*
decisions taken during the run, so scoring cannot draw a new random number and
thereby change the run it is scoring.

### 5.3 Simulation source (`sources/sim_source.py`, `sim/pattern_sim.py`)

`PatternSim` flies deterministic left-hand pattern traffic at a fixed headway;
`SimSource` steps it one second at a time and converts each truth aircraft into
observations through the sensor model. `truth_landings()` returns the
simulation's landing times restricted to aircraft the station could observe
(ADS-B or radio), so silently unequipped traffic is never graded.
`ground_truth()` exists for a debug view only and is never reachable from the
engine.

### 5.4 Trajectory replay (`sources/trajair.py`)

* Tolerant column aliases (`time`/`timestamp`/`epoch`, `callsign`/`icao24`,
  `lat`/`latitude`, …), but `time`, `callsign`, `lat` and `lon` are required: a
  missing column raises and an unparsable row is skipped, never zeroed.
* A dedicated adapter for the published TrajAir raw day files (`Date`, `Time`,
  `Tail`, `Altitude` signature), where altitude is height above the field and
  "on ground" must be inferred from radius, speed and climb rate.
* Rows are downsampled to at most one observation per aircraft per
  `sample_interval_s`, so the engine sees a realistic 1 Hz feed instead of a
  dense research dataset.
* The dataset content hash (`file_hash`) is recorded in provenance, so a run can
  be traced to the exact file.

### 5.5 Live receiver (`sources/live_receiver.py`)

Interface and safety property only: `TRANSMIT_SUPPORTED = False` and `start()`
raises `NotImplementedError`. There is no socket and no transmitter anywhere in
the package.

---

## 6. Backend: truth and scoring (`engine/metrics.py`)

Ground truth lives only here and only **after** a run. It is never imported by
`pipeline.py`.

| Metric | Definition |
|---|---|
| `landing_order_accuracy` | Fraction of evaluated updates whose predicted order equals the *complete* eventual observed order |
| `landing_order_accuracy_common` | Same, restricted to aircraft present in both orders — the operationally meaningful one |
| `kendall_tau` | Mean Kendall tau-a between predicted and observed order |
| `breakdown_precision` | `|alert pairs ∩ actual pairs| / |alert pairs|` |
| `breakdown_recall` | `|alert pairs ∩ actual pairs| / |actual pairs|` |
| `warning_lead_time_s` | Seconds between the first alert on a pair and the later landing of that pair |
| `false_alerts_per_hour` | Alerts with no corresponding order change, per simulated hour |
| `order_flips_per_minute` | Pairwise order swaps per minute of simulated time |

Two definitions matter for correctness:

* **changed pair** = an *unordered* pair of aircraft whose relative order differs
  between two orders. One adjacent swap is one changed pair. Using directed
  pairs would count every swap twice and halve recall (audit finding F3).
* **actual pairs** = `changed_pairs(first predicted order, observed order)`;
  **alert pairs** are `spacing`/`order` breakdowns stored as a sorted callsign
  pair.

`evaluate_run(record)` returns `status='ok'` plus the metrics, or
`status='no_truth'` with no metrics when there is no observed landing order. The
UI must then show `No data yet - run Model Testing`; nothing is invented.

---

## 7. Backend: storage (`skynexius/storage/`)

SQLite, WAL journal, foreign keys on, one row in `runs` per finished run and
`ON DELETE CASCADE` everywhere else — a run is either complete or absent.

| Table | Contents |
|---|---|
| `meta` | `schema_version` (2) |
| `runs` | Provenance: `created_utc`, `engine_version`, `git_commit`, `source_kind`, `source_name`, `dataset_path`, `dataset_hash`, `seed`, full `settings_json`, `settings_hash`, `model`, `status`, `frame_interval_s`, `frames`, `hours`, `notes_json` |
| `metrics` | Long format `(run_id, model, metric, value, unit, n)` — adding a metric needs no migration, and a missing metric is simply a missing row |
| `frames` | Downsampled snapshot payloads (JSON) per saved time step, read by replay and charts only |
| `landings` | Landings the **engine inferred** |
| `truth_landings` | Observed landings from the dataset — the only source of ML labels |
| `alerts` | Aggregated breakdowns per `breakdown_id` with first/last time and occurrences |
| `aircraft` | Per-callsign first/last seen, landing count, best/worst rank |

`Database` API (all reads return only stored values):

* `save_run(record, frame_interval_s=2.0, git_commit='', notes={}) -> run_id` —
  transactional; computes `evaluate_run` once at save time.
* `report(run_id)` — the run row, its metrics, landings, alerts and aircraft.
* `frames(run_id)` — the stored snapshot payloads.
* `metrics_for(run_id)`, `runs(limit=...)`.

Keeping `landings` and `truth_landings` apart is deliberate: training labels must
come from the dataset's observed landings, never from the engine's own
detections.

`storage/queries.py` is the only module the statistics UI imports. It exposes
`summary`, `has_metrics`, `comparison`, `comparison_rows`, `order_accuracy`,
`breakdown_quality`, `timing`, `arrivals_by_period`, `departures_by_period`,
`adoption_levels`, `aircraft_table`, `metric_by_model` and the `EMPTY_MESSAGE`
constant. Every function returns an empty structure when nothing is stored, so
the UI can show the exact empty-state text instead of a zero.

## 8. Backend: threading (`skynexius/workers/`)

### 8.1 `StreamWorker` — the live Home view

A `QThread` that owns its own `Engine` and a `SimSource`:

* one simulation second per `tick_s`, sleeping `wall_ms` (25 ms) between steps —
  about 40× real time;
* a snapshot is emitted every `emit_every` (5) steps, so the UI repaints at a few
  hertz rather than 40;
* signals: `snapshot_ready(object)`, `progress(done_s, duration_s)`,
  `status(str)`, `failed(str)`, `finished_run(dict)`;
* `request_stop()` sets a flag the loop checks at the next tick;
* the UI thread only ever receives immutable `Snapshot` objects, so a slow paint
  or a modal dialog cannot stall the simulation.

### 8.2 `ModelTestWorker` — one experiment

* Builds its own `Engine(primary_model=...)`, walks a source to its end and
  appends every snapshot to `frames`;
* resolves truth **after** the loop (the simulation's landing times only exist
  then), so truth never enters the engine's input path;
* saves through `Database.save_run(..., frame_interval_s=2.0)`, which stores a
  downsampled frame series;
* emits `progress`, `status`, `run_saved(run_id)`, `failed`;
* a cancelled or failed run is never saved — a half experiment must not become a
  row that later charts read.

## 9. Backend: offline tools, settings and determinism

### 9.1 Training (`train.py`, `cli train-ml`)

* Features: `engine/features.py` — distance, path, speed, height, height above
  glide path, heading error, lateral offset, vertical speed, position sigma,
  ghost flag and four leg indicators. Nothing about the future.
* Target: `log(true_time_to_threshold / physics_time_to_threshold)`, so physics
  stays the baseline and the GBM only corrects it.
* Labels: `truth_landings`. Split: by dataset group (one file = one group), so
  frames from the same run or the same day never appear on both sides.
* Refuses thin data (`MIN_SAMPLES = 200`, `MIN_GROUPS = 2`) and writes a JSON
  provenance block alongside the joblib artifact.

### 9.2 Adoption simulation (`adoption.py`, `cli adopt`)

Five adoption levels (0/25/50/75/100 %). Arrivals are planned
`min_gap_s + 15 s` apart; a planned time gets a timing error whose sigma is
smaller when the aircraft is assisted (4 s) than when it is not (18 s). The same
planned times and the same standard-normal draws are reused at every level
(paired design), so only adoption differs. A conflict is an adjacent pair whose
actual gap falls below `min_gap_s`. Every surface labels this
`simulation results`.

### 9.3 Export (`export.py`)

`report_csv_text()` / `write_report_csv()` and `build_report_figure()` /
`write_report_png()` are built from `Database.report()` only. Matplotlib is
imported lazily with the Agg canvas, so an export needs no display and no Qt.

### 9.4 Settings (`settings_store.py`, `ui/settings_tab.py`)

* Location: `data/settings.json`.
* Only names that exist on `EngineSettings` are applied; an unknown key raises
  `ValueError` instead of being ignored.
* Only values that differ from the documented defaults are written, so a future
  default change takes effect unless the user deliberately overrode it.
* The engine never reads the file: the UI loads it, builds an `EngineSettings`
  and passes it to the worker, which copies it into the engine at start.

### 9.5 Determinism and provenance

Every saved run carries the seed, the full settings JSON and its 16-hex-digit
hash, the source name and kind, the dataset path and SHA-256 prefix, the model,
the engine version and the git commit. Nothing is randomised outside seeded
generators (`sim.PatternSim`, `sources.SensorModel`, `order.OrderModel`,
`adoption`), and the Monte-Carlo generator is reseeded per update, so a report
row can always be traced to the settings and data that produced it.

---

## 10. Frontend: the PyQt6 application (`skynexius/ui/`)

### 10.1 Entry point and window

`python -m skynexius.ui` → `ui/__main__.py` → `ui/app.main()`:

1. Creates a `QApplication`, sets the application name and one dark stylesheet
   (backgrounds `#0b1220`, panels `#111a2b`, borders `#1f2c44`).
2. Builds `MainWindow`, connects `app.aboutToQuit` to `home.shutdown` and
   `testing.shutdown`, so the worker threads are stopped even if the window
   manager never delivers `closeEvent`.
3. Shows the window and enters the event loop.

`MainWindow` owns a `QTabWidget` with four tabs and a permanent status bar:

```
Home | Historical Statistics | Model Testing | Settings
status bar: [RECEIVE ONLY - ADVISORY ONLY]        [N57 rwy 24 - CTAF 123.05]
```

Switching tabs triggers `_on_tab_changed`, which calls `StatsTab.refresh()` when
the statistics tab becomes visible, so a run saved seconds ago appears without
restarting the app.

### 10.2 Widget responsibilities

| Widget | File | Renders | Never does |
|---|---|---|---|
| `HomeTab` | `home_tab.py` | Mode selector, stream controls, age label, and a `QStackedWidget` with the three pages | Build a source, compute an ETA |
| `SkyMap` | `map_widget.py` | `QPainter` drawing: runway polygon, dashed centre line, threshold bar, pattern legs, measured arrows, ghost circles, callsign/altitude/speed/leg labels, rank badges, `1 nm` scale bar, off-map counter, permanent `RECEIVE ONLY - ADVISORY ONLY` text | Read a simulator or a database |
| `OrderStrip` | `order_strip.py` | Ranked order table + "next aircraft in N s" line | Sort aircraft itself |
| `AlertPanel` / `AlertController` | `alerts.py` | Banner, alert table, acknowledge/snooze, warning pop-up and beep | Decide whether something is a breakdown |
| `PilotView` | `pilot_view.py` | Own-aircraft selector, stat grid, order table with `you/ahead/behind`, permanent `SIMULATION ONLY - TRANSMIT DISABLED` banner | Transmit, compute a rank |
| `AdvisoryPage` | `advisory_page.py` | Latest reply with its age (stale past 60 s), this-update advisory table | Compose text |
| `ModelTestingTab` | `testing_tab.py` | Dataset/model/seed controls, run queue, progress, run table, report pane, export buttons, replay panel | Score a run itself |
| `ReplayPanel` | `replay.py` | Play/pause, slider, 1×/2×/4× over the stored frames of one run | Recompute anything |
| `StatsTab` / `ChartPanel` | `stats_tab.py` | Five matplotlib panels (`FigureCanvasQTAgg`) plus a per-aircraft table, from `storage.queries` only | Import the engine or recompute a metric |
| `SettingsTab` | `settings_tab.py` | Editors for every scalar `EngineSettings` field, Save/Reset | Change a running engine |

### 10.3 Signal flow for one live update

```
StreamWorker.snapshot_ready(Snapshot)
   └─► HomeTab.apply_snapshot(snapshot)
         ├─► SkyMap.set_snapshot()          repaint()
         ├─► OrderStrip.set_snapshot()      table rows, status line
         ├─► AlertPanel.update_snapshot()   AlertController.update() → changed → _refresh()
         │                                  warning_raised → pop-up + QApplication.beep()
         ├─► PilotView.apply_snapshot()     own aircraft + order table
         ├─► AdvisoryPage.apply_snapshot()  latest reply + advisory table
         ├─► _refresh_mismatch()            radio leg vs track leg
         ├─► _refresh_counters()            operational counters
         └─► _update_age()                  age label + STALE flags everywhere
```

`HomeTab` also runs a 500 ms `QTimer` that recomputes the snapshot age. Data older
than `stale_after_s` (3 s) is flagged as stale in the age label **and** handed to
`SkyMap`, `OrderStrip`, `PilotView` and `AdvisoryPage` via `set_stale(True, age)`.
A frozen picture is the most dangerous UI state — it looks live — so it is made
explicit rather than left to the operator's intuition.

### 10.4 Read-only guarantees in the UI

* Every number on every page is a field of a `Snapshot` or a stored row. There is
  no ETA, rank or metric computed in `ui/`.
* The statistics tab imports `storage.queries` and `Database` and nothing from
  `engine/` (`tests/test_stats.py` enforces it with an AST check).
* Empty states are the single string `queries.EMPTY_MESSAGE`
  (`No data yet - run Model Testing`), so "no data" can never look like zero.
* The replay panel renders stored `Snapshot.from_dict()` payloads; it never
  starts an engine.
* `AlertController` keeps alert identity across updates: an acked or snoozed
  alert stays acked/snoozed until it has not been seen for 10 updates
  (`forget_after`), and a brand-new alert identity is always shown.
* Pilot-facing pages carry a permanent banner, and the window status bar carries
  `RECEIVE ONLY - ADVISORY ONLY` permanently.
* `set_stale()` is implemented by every snapshot consumer (`SkyMap`,
  `OrderStrip`, `PilotView`, `AdvisoryPage`), so no page can silently keep
  showing old data as if it were current.

### 10.5 Model Testing flow

```
Run experiment
  └─ build_queue()              one (model, seed) per selected model × seed
      └─ _start_next()          pops the queue, builds the source + truth
          └─ ModelTestWorker.start()
              ├─ progress(done_s, total_s) ─► progress bar
              ├─ status(text)             ─► status line ("physics seed 0: running")
              ├─ run_saved(run_id)        ─► load_runs() + show_report(run_id)
              │                              └─ _load_replay(run_id) reads Database.frames()
              └─ finished                  ─► _start_next()
Cancel → queue cleared, worker stop requested, nothing saved
```

`show_report` rebuilds the report text from `Database.report()` only, and the
export buttons call `export.write_report_csv()` / `write_report_png()` on that
same dict.

### 10.6 Statistics and settings specifics

* `StatsTab.refresh()` opens the database, calls the `queries` functions and
  feeds each panel; a panel with no rows calls `clear()` and shows the
  `QStackedWidget` empty label.
* Chart labels include `n=<runs>` so a mean is never shown without its sample
  count.
* The **Period** selector (`day`/`week`/`month`/`all`) regroups arrivals and
  departures; it does not filter the metric panels.
* `SettingsTab.reload()` loads defaults + saved overrides, `save()` coerces each
  edited value to its default's type, rejects non-numbers per field, writes the
  overrides and emits `settings_changed`. `reset()` deletes the file.

### 10.7 Threading and shutdown

* One `QThread` per stream and one per experiment. The UI never blocks on the
  engine; it only receives snapshots through queued signals.
* `HomeTab.stop_simulation()` calls `request_stop()` then `wait(3000)`.
* `HomeTab.shutdown()` and `ModelTestingTab.shutdown()` are wired to both
  `closeEvent` and `app.aboutToQuit`.
* Worker failures are surfaced as `failed(str)` → `error: <Type>: <message>` in
  the status line. Errors are never swallowed.

---

## 11. One update, end to end

1. `StreamWorker.run()` builds a `SimSource`, calls `start()` and loops
   `t_s = 0, 1, 2, …`.
2. `source.observations(t_s)` steps the simulation, runs the sensor model and
   returns the ADS-B measurements plus any radio leg calls received in that
   second.
3. `Engine.update(t_s, observations)` runs the nine steps of section 4 and
   returns a `Snapshot`.
4. Every fifth step the snapshot crosses a queued signal into the UI thread.
5. `HomeTab.apply_snapshot()` pushes it into the map, order strip, alert panel,
   pilot view, advisory page, mismatch table and counters.
6. If it was a Model Testing run instead, `ModelTestWorker` keeps every snapshot,
   scores the finished stream with `metrics.evaluate_run`, and stores the run,
   its metrics, its frames, its landings, its alerts and its aircraft in SQLite.
7. `StatsTab.refresh()` later reads those rows through `storage.queries`; the
   replay panel reads the stored frames. No engine code runs while either does.

---

## 12. Key data records

All records are frozen dataclasses in `engine/types.py`; units are in field names.

| Record | Fields (abridged) | Notes |
|---|---|---|
| `Observation` | `track_id`, `received_at_s`, `source`, `lat_deg`, `lon_deg`, `alt_ft`, `gs_kt`, `trk_deg`, `vs_fpm`, `callsign`, `leg_call`, `sigma_nm`, `on_ground` | The engine's only input. `source` ∈ `ADSB`/`RADIO`/`SIM`/`REPLAY`; a `RADIO` record has `leg_call` set and `NaN` coordinates |
| `Track` | the above plus `is_ghost`, `first_seen_s`, `last_seen_s`, `leg`, `leg_confidence`, `leg_hint`, `eta_s`, `eta_sigma_s` | `leg` ∈ `ENTRY`/`DOWNWIND`/`BASE`/`FINAL`/`DEPARTURE`/`UNKNOWN` |
| `OrderEntry` | `rank`, `track_id`, `callsign`, `eta_s`, `eta_sigma_s`, `confidence` | `confidence` = P(lands exactly at `rank`) |
| `PairConfidence` | `a`, `b`, `p_a_before_b` | Used by the `order` breakdown and the UI |
| `Breakdown` | `breakdown_id`, `kind`, `severity`, `aircraft`, `t_s`, `gap_s`, `probability`, `explanation`, `hint`, `observed_leg` | Stable id per `(kind, aircraft)` |
| `Advisory` | `advisory_id`, `kind`, `aircraft`, `text`, `severity`, `t_s`, `template` | `text` always produced by `TEMPLATES` |
| `Snapshot` | `t_s`, `tracks`, `order`, `pairs`, `breakdowns`, `advisories`, `landings`, `runway_free_at_s`, `counters` | Immutable; `.to_dict()` is JSON-ready and is what the future phone API would serve |

## 13. Extending the project safely

| Goal | Do this | Do not |
|---|---|---|
| Add an airport | Add an `AirportSpec` to `engine/config.py` `AIRPORTS` with sourced threshold/heading/length; the UI and geometry pick it up | Hard-code coordinates in the UI |
| Add a predictor | Implement `predict(track, geometry, settings, now_s) -> Prediction` in `models/`, register it in `MODELS` and `MODEL_ORDER` | Import it from the pipeline directly |
| Add a tunable | Add a typed field with its unit and a comment (`documented` / `dataset-derived` / `placeholder`) to `EngineSettings`; the Settings tab and `settings_store` pick it up automatically | Read a file or an env var inside `engine/` |
| Add a metric | Compute it in `metrics.evaluate_run` and add its unit to `storage.db.METRIC_UNITS`; chart it via `storage/queries` | Compute it in `ui/` |
| Add a chart | Add a `ChartPanel` in `stats_tab.py` fed by a new `queries` function | Import the engine into the stats tab |
| Add a traffic source | Implement `TrafficSource` + `SourceMeta` in `sources/`, keeping truth outside the observation stream | Pass truth or a landing label to `Engine` |
| Add advisory wording | Add a template to `TEMPLATES`, run `tests/test_advisories.py` | Compose free text anywhere |
| Serve the picture to a phone | Serve `Snapshot.to_dict()` from a read-only `api/` module bound to 127.0.0.1 | Add any write/transmit endpoint |

If an interface in `docs/CONTRACT.md` must change, edit that file first, then the
code — the contract is the anchor a long session re-reads instead of re-deriving.

## 14. Known gaps and risks (as of 0.2.0)

| Area | State |
|---|---|
| Live ADS-B input | Stub only (`live_receiver.start()` raises). Home runs the simulation |
| Phone view (Phase 6) | Not started; `fastapi`/`uvicorn` are optional requirements; `api/` does not exist yet |
| BlueSky adapter | Optional Phase 2 item, not present |
| Simulation motion | Constant speed along straight legs (no wind, no turn dynamics) |
| ETA correlations | Only per-aircraft sigmas; shared errors (one wind forecast) are not modelled, which makes confidence optimistic |
| ML model | Needs ≥ 200 labelled samples over ≥ 2 dataset groups; no artifact ships with the repository |
| TrajAir results | The loader's landing detection is an inference; no TrajAir metric is validated here |
| Airports | One active runway and one CTAF per airport; only N57 and KBTP are configured |
| Numeric tunables | Many are documented placeholders and must not be quoted as operational |
| Versioning | Schema version 2; results from engine v0.1.0 are not comparable with v0.2.0 |
| Staleness | The UI declares data stale after 3 s of wall-clock silence; a slow machine under heavy load can show the badge while a run is still progressing |

## 15. Working on the project

```powershell
# every test file, each in its own process
C:\Users\kavet\anaconda3\envs\skynexius\python.exe tests\run_all.py

# one test
C:\Users\kavet\anaconda3\envs\skynexius\python.exe tests\test_engine_purity.py

# headless run, saved
C:\Users\kavet\anaconda3\envs\skynexius\python.exe -m skynexius.cli sim --minutes 10 --save

# stored run, printed
C:\Users\kavet\anaconda3\envs\skynexius\python.exe -m skynexius.cli report --run 1

# rebuild these guides as PDF
C:\Users\kavet\anaconda3\envs\skynexius\python.exe tools\md_to_pdf.py docs\HOW_TO_USE.md docs\HOW_IT_WORKS.md
```

The tests are plain scripts with a `check()` helper driven by `tests/harness.py`
(pytest is not installed in this environment), so a new test only has to
`sys.exit(1)` on failure to be picked up by `run_all.py`.

`tools/md_to_pdf.py` converts Markdown to PDF with `markdown-it-py` (already in
the environment through `textual`) and Qt's rich-text engine (`QPdfWriter`), so
rebuilding the guides needs no LaTeX, browser or extra install.

## 16. Where to read more

| Document | Contents |
|---|---|
| `docs/CONTRACT.md` | The frozen engine interface, invariants, units, stage contracts |
| `docs/ARCHITECTURE.md` | Package map and the reasons behind the main design choices |
| `docs/ASSUMPTIONS.md` | Every assumption and placeholder value, with its source |
| `docs/PHASES.md` | What is implemented, what is stubbed, and the audit findings F1–F7 |
| `docs/HOW_TO_USE.md` | Operator guide (this document's companion) |
| `docs/HOW_TO_USE.pdf`, `docs/HOW_IT_WORKS.pdf` | Rendered PDFs of both guides (rebuild with `tools/md_to_pdf.py`) |
| `tests/` | Executable statements of every guarantee above |








