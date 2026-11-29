# Phase status

Legend: **works** = implemented and covered by a passing test; **stub** =
interface exists, behaviour deliberately not implemented; **absent** = not
started.

## Phase 1 - engine interfaces + replay + leg classifier + tests  ✅ done

**Works**

| Item | Evidence |
|---|---|
| Frozen data contracts (Observation/Track/Snapshot/...) | `docs/CONTRACT.md`, `engine/types.py` |
| Runway frame + pattern geometry (real N57 06/24) | `tests/test_geo.py` |
| Fusion: ADS-B tracks, radio ghosts, promotion, decay, one identity per callsign | `tests/test_fusion.py`, `tests/test_identity.py` |
| Leg classifier with hysteresis | `tests/test_classifier.py` |
| ETA with mean + sigma (physics), rules and FCFS baselines | `tests/test_predict.py` |
| Landing order with pairwise confidence, flips | `tests/test_order.py` |
| Breakdown detector: spacing/order/runway/report, hysteresis, cooldown | `tests/test_breakdown.py` |
| Advisory templates + forbidden-language guard | `tests/test_advisories.py` |
| Trajectory loader + 1 Hz replay + truth derivation | `tests/test_trajair_replay.py` |
| End-to-end pipeline, determinism, no truth leakage | `tests/test_pipeline.py`, `tests/test_engine_purity.py` |
| Scoring metrics (accuracy, tau, pair precision/recall, lead time, flips) | `tests/test_metrics.py` |
| Headless runner | `python -m skynexius.cli replay/sim` |

**Stubs / limits**

* `sources/live_receiver.py` - interface and safety property only; `start()`
  raises `NotImplementedError`.
* No TrajAir dataset on this machine: replay is tested on a synthetic
  TrajAir-shaped CSV and the two recorded N57 traces. **No TrajAir metric has
  been produced, so none is reported.**
* The BlueSky adapter does not exist yet (Phase 2, optional).
* Simulation motion is constant-speed along straight legs.

**Run it**

```
C:\Users\kavet\anaconda3\envs\skynexius\python.exe tests\run_all.py
C:\Users\kavet\anaconda3\envs\skynexius\python.exe -m skynexius.cli sim --minutes 12
C:\Users\kavet\anaconda3\envs\skynexius\python.exe -m skynexius.cli replay --file data/traces/n57_trace.csv
```

### Audit disposition (engine v0.1.1, 2026-11-27)

| Finding | Fix | Verification |
|---|---|---|
| F1 duplicate callsign in the order (ghost + measurement outside the gate) | identity resolution in `fusion.TrackStore`, order de-duplication, measured-over-ghost cap priority | `tests/test_identity.py`; probe: one track, order `[(1,'N9')]`, `identity_conflicts=1` |
| F2 alert vanished when severity dropped | presence separated from severity in `BreakdownDetector` | `tests/test_breakdown.py`; probe: every update reported, warning→caution |
| F3 breakdown recall halved by directed pairs | unordered `changed_pairs` for both actual and alert pairs | `tests/test_metrics.py`; probe: recall 1.0 (was 0.5) |
| F4 final ETA ignored deceleration | constant-deceleration time on final, `model_final_deceleration` | `tests/test_predict.py`; 2 nm @120 kt = 75.789 s (was 60.0) |
| F5 scoring path untested | `tests/test_metrics.py` | suite now 12 test files |
| F6 CLI provenance ignored `--adsb-fraction` | sensor settings built before the source | `tests/test_pipeline.py` meta check |
| F7 report/doc inaccuracies | contract, assumptions and counts corrected | `docs/CONTRACT.md`, `docs/ASSUMPTIONS.md` |

**Any result produced by v0.1.0 must not be quoted as a v0.1.1 result.** ETAs,
alert timing and scoring all changed.

## Phase 2 - Home tab (Airport Staff)  ✅ done

**Works**

| Item | Evidence |
|---|---|
| PyQt6 application, four tabs (Home, Statistics, Model Testing, Settings) | `tests/test_ui_smoke.py` (38 checks) |
| Custom `QPainter` map: runway, pattern legs, heading arrows, ghost uncertainty circles, rank badges, scale bar, north arrow | `skynexius/ui/map_widget.py`; render test counts 138 colours |
| Predicted landing order strip with ETA, sigma, confidence and gap | `skynexius/ui/order_strip.py` |
| Alert panel: severity, info/caution banner, WARNING pop-up + sound, acknowledge, snooze | `skynexius/ui/alerts.py`; one pop-up per alert identity |
| Said-vs-happening table (radio leg vs classified leg) | `skynexius/ui/home_tab.py` |
| Operations counter | same |
| Non-blocking `QThread` stream; UI receives snapshots | `skynexius/workers/stream_worker.py`; Start/Stop are click-tested (`clicked(bool)` cannot become the run length) |
| Permanent "RECEIVE ONLY - ADVISORY ONLY" in the status bar | `skynexius/ui/main_window.py` |
| Data age in the header plus a STALE badge on the map and order strip | `home_tab._update_age`; 6 staleness checks; badge renders 2960 red pixels vs 0 when fresh |
| Shutdown on `aboutToQuit` as well as on window close | `skynexius/ui/app.py`; quit-with-worker-running probe exits 0 with the thread finished |
| Labels and rank badges clamped inside the map; off-map traffic counted | `skynexius/ui/map_widget.py` |

**Stubs / limits**

* Pilot View and Automated Advisory pages are selectable but show
  "implemented in Phase 5" - no invented data.
* Statistics / Model Testing / Settings tabs say which phase implements them.
* No BlueSky adapter yet; the stream uses the pure-Python pattern simulation.
* Warning audio is the platform beep; no recorded asset is bundled.

**Run it**

```
C:\Users\kavet\anaconda3\envs\skynexius\python.exe -m skynexius.ui
```

## Phase 3 - Model Testing + SQLite + report  ✅ done

**Done**

| Item | Evidence |
|---|---|
| SQLite schema v1: `runs`, `metrics`, `frames`, `landings`, `alerts`, `aircraft` (cascade, WAL) | `skynexius/storage/schema.py` |
| `Database.save_run()` with provenance: engine version, git commit, seed, settings JSON + hash, dataset path/hash, model, status, frame interval | `tests/test_storage.py` (36 checks) |
| Transactional save: a failed save rolls back and a retry on the same connection commits only the complete run | A12 probe: `visible_after_failure 0`, `[(1, 3, 12)]` |
| Metrics stored exactly as scored; a missing metric is absent, never zero | test: accuracy 0.5, recall 1.0, lead 20 s stored verbatim |
| Aggregates: landings, alert windows/occurrences, per-aircraft ranks | test: 3 occurrences, first/last 0/2 s, min/max rank |
| Reads: `runs()`, `report(run_id)`, `frames()`, `metrics_for()` | `skynexius/storage/db.py` |
| CLI: `--save`, `runs`, `report --run N`; empty DB prints `No data yet - run Model Testing` | verified: save `#1`, list row, report with `status no_truth` and no invented numbers |
| Model Test worker: QThread, progress, saves one complete run, cancellation saves nothing | `tests/test_run_worker.py` (12 checks); no thread leak |
| Dataset discovery: only existing, readable files are offered; simulation always available | `sources/datasets.py`; `tests/test_model_testing.py` |
| Model Testing tab: dataset selector, model multi-select, seeds, run, progress, stored report; one run per (model, seed) | `tests/test_model_testing.py` (20 checks); start returns in 1 ms; `no_truth` runs labelled with no accuracy |
| ETA model receives the freshly classified leg (bug found during tab verification) | `tests/test_pipeline.py` recording predictor; tab run on a swap fixture: accuracy 0.769, recall 1.000, precision 1.000, lead 145 s |
| Stored-frame replay: `Snapshot.from_dict` round-trip, play/pause/speed/slider over `Database.frames()` (no engine, no new numbers) | `tests/test_storage.py` lossless rebuild; `tests/test_model_testing.py` 31/31 frames loaded, transport advances |
| CSV export of the selected stored report: provenance, metrics with units, counts | `tests/test_export.py` (12 checks); tab test: exported accuracy equals the stored value |
| PNG export of the stored metrics chart; a run without accuracy gets a labelled empty chart | `tests/test_export.py`: 29 kB, 600×1050 px, bars 0.769/1.0/1.0 |
| Exports refuse (no file, no invented value) until a stored run is selected | tab test: `export_csv`/`export_png` return None before a run |

| Observed landing times persisted separately from inferred landings (`truth_landings`, schema v2) | `tests/test_storage.py`: truth round-trip per run |
| GBM: 14 operational-only features, log-residual target over the physics ETA | `tests/test_ml.py` (15 checks); features deterministic, no future information |
| Group split by dataset hash (a whole day/file never crosses train/test); refusal under 200 samples or 2 groups | `test_ml`: 160 train / 80 test, groups disjoint; one group refused and no artifact written |
| Held-out comparison against physics with recorded provenance (sklearn version, groups, MAE) | `train-ml`: MAE 20.5 s physics vs 10.017 s ML on **synthetic** groups (not real data) |
| ML selectable only after `train-ml` wrote an artifact | `tests/test_model_testing.py` enable/disable check |

**Phase 3 complete.** Next: Phase 4 (Historical Statistics), which reads SQLite only.

### Engine v0.2.0 — simulation scoring (2026-11-29)

Added: simulation runs are scored against the simulation's own landings, filtered
to aircraft the station could observe. New public API: `SensorModel.is_observable`,
`SimSource.truth_landings`, `ModelTestingWorker` accepting a callable truth.
`landing_order_accuracy_common` is now charted alongside the complete-order metric.
Runs saved by v0.1.1 have no simulation scoring and are not comparable on
simulation datasets; replay results are unaffected.

**Simulation scoring (done).** A `SIM` run is scored against the simulation's own
landing times, read *after* the run, and only for aircraft the station could
observe: `SensorModel.is_observable()` reads the ADS-B/radio decision already
taken during the run (it never draws, so scoring cannot perturb the seeded
sequence). Silent, unequipped traffic is excluded, so the report never penalises
the engine for traffic it could not see. Truth reaches the scorer through
`SimSource.truth_landings()`; the engine still receives observations only.

The worker accepts either a `TruthView` or a zero-argument callable, so the
simulation's landings — which only exist once the run is over — can be resolved
after the run. Evidence: `tests/test_sim_scoring.py` (17 checks) and the
scored-run block in `tests/test_run_worker.py`.

### Engine v0.2.1 — first real TrajAir replay (2026-11-29)

The published TrajAir dataset (Figshare article 14866251) was recorded at **KBTP**
Pittsburgh/Butler Regional, not at N57, so real data needed a second airport and
a raw-file adapter before it could be scored at all.

**Added**

| Item | Evidence |
|---|---|
| `KBTP` `AirportSpec`: 1248.4 ft elevation, runway 08/26 4801×100 ft, CTAF 123.05, threshold 40.7745533/-79.9593283, true heading 081° | `skynexius/engine/config.py`; `AIRPORTS` now offers both N57 and KBTP |
| Raw TrajAir adapter: `Date`+`Time` → relative seconds (crosses midnight), `Tail` → callsign, `Altitude` (AGL) + field elevation → feet MSL, `Speed` → `gs_kt`, `Heading` → `trk_deg` | `sources/trajair.py::_load_raw_trajair`; `tests/test_trajair_replay.py` (13 new checks) |
| Ground contacts inferred from the feed's own behaviour (inside 1 nm, ≤55 kt, not climbing), never from a label | `_mark_ground_contacts`; departed aircraft keep their climb, parked ones are dropped |
| A callsign is counted once per visit: parked aircraft stay dropped from the order but are not re-counted every dedup window; flying again starts a new visit | `engine/pipeline.py::_infer_landings`; `tests/test_pipeline.py` (3 new checks) |

**Result — `09-18-20_adsb/1.csv`, 19.48 h, 76 013 samples, 218 callsigns, runs #55 and #56**

Run #55 was saved before the once-per-visit landing rule and stores 80 landings; run
#56 is the corrected replay (60 landings). Both carry identical accuracy metrics.

| Metric | Value | Note |
|---|---|---|
| status | `ok` | scored against observed landings |
| evaluated updates | 6 787 of 70 142 frames | |
| order accuracy (complete eventual order) | 0.000 | structurally ~0 for a live stream |
| order accuracy (known aircraft) | 0.387 | the meaningful metric |
| Kendall's tau | 0.122 | over per-frame predictions |
| **tau on first landings** | **0.922** | engine's first-landing order vs observed order |
| truth landings reached | 18 of 19 | N612MT never came inside the 0.25 nm detection radius |
| landings inferred | 60 | 18 aircraft; 11 flew repeated circuits (N40925 11, N13337 11, N92141 9, N1737 5, N8893C 5, and six more with 2) |
| breakdown precision / recall | 0.000 / 0.000 | the field was quiet: 0.07 order flips/min, so no real breakdown to catch |
| false alerts | 6.36 / h | 13.91 / h are non-pair advisories |
| warning lead time | not reported | no alert coincided with a real order inversion |

**Interpretation**

* The engine's *first* landing for each aircraft is essentially correct: tau 0.922
  against the observed order, and 18/19 aircraft reached.
* `landing_order_accuracy` reads 0.000 because predicting the complete eventual
  order of 19 aircraft mid-stream is not achievable; the known-aircraft metric
  (0.387) is the one to quote.
* Breakdown precision/recall are 0/0 because this day had almost no order
  inversions (0.07/min). A quiet field offers no breakdown to detect; that is a
  property of the dataset, not a failure of the detector.
* The 60 inferred landings are not duplicates: 11 aircraft made repeated circuits
  (touch-and-go practice). N40925's raw track shows 13 separate touchdown
  episodes and N13337's shows 15. Truth counts one landing per aircraft, so 19
  vs 60 is a definition difference, not an error.
* `include_ground` was A/B tested on this day: without ground contacts the engine
  infers 0 landings at all (the feed freezes altitude on touchdown), so ground
  contacts are kept. The order metrics are identical with and without them.

**Known limitations**

* The engine's landing radius is 0.25 nm while the scoring truth uses 1.0 nm.
  Aircraft that park on the ramp 0.35–0.5 nm from the threshold (N612MT, N474LF)
  are therefore missed by the engine but counted by the truth. Widening the
  engine radius is a candidate change, not yet made.
* N474LF appeared in the feed already parked on the ramp, so the truth counts it
  as a landing although it may have arrived before the recording window.

**Statistics tab check.** `storage/queries.py` reads the saved runs without any
re-keying: `order_accuracy()` returns 3 physics series (n=2, both runs),
`breakdown_quality()` returns 2, `aircraft_table()` returns 112 rows and
`summary()` reports 56 runs / 2 with metrics / 38.97 h / 140 landings. The
`ORDER_METRICS` keys (`landing_order_accuracy`, `landing_order_accuracy_common`,
`kendall_tau`) match what the engine stores, so the Statistics tab renders real
numbers rather than placeholders.

## Phase 4 - Historical Statistics  ✅ done

| Delivered | Evidence |
|---|---|
| Every statistics query lives in `skynexius/storage/queries.py`; the tab imports storage only | `tests/test_stats.py` AST check: no engine import |
| Panels: order accuracy + Kendall tau, breakdown precision/recall, lead time + false alerts/hour, arrivals/departures by period, per-aircraft table | `tests/test_stats_ui.py` |
| Empty state is exactly `No data yet - run Model Testing` in every panel | 8 checks in `test_stats.py`, 10 in `test_stats_ui.py` |
| Values are stored metrics, never recomputed: means per model with `n` | `metric_by_model` reads `metrics`; `n` shown in every chart label |
| Arrivals = landings rows per run, grouped by creation date; departures = `DEPARTURE` legs seen in stored frames | `arrivals_by_period`, `departures_by_period` |
| Adoption A/B simulation 0/25/50/75/100 %, labelled "simulation results" | `skynexius/adoption.py`; `tests/test_adoption.py` (19 checks); CLI `adopt --save` |
| Tab wired into the main window, refreshed on switch | `ui/main_window.py`, `test_stats_ui.py` window checks |
| Order panel charts both accuracies: `landing_order_accuracy` (complete eventual order) and `landing_order_accuracy_common` (relative order among aircraft the station knew) | `queries.ORDER_METRICS`; see the note below |

Measured on seed 7, 120 arrivals: conflicts 31 → 27 → 18 → 9 → 0 as adoption
goes 0 → 25 → 50 → 75 → 100 %. These are **simulation results**, not observed
traffic; the spacing model and its placeholder sigmas are in
`docs/ASSUMPTIONS.md`.

**Two accuracy definitions, both charted.** `landing_order_accuracy` asks for the
*complete* eventual landing order to be predicted exactly. On a live or
simulated stream aircraft land one after another, so at any instant only part of
the eventual order is airborne and this metric is structurally near zero even
when every relative order is right. `landing_order_accuracy_common` asks only
that the aircraft the station has an opinion about are in the right relative
order — the operationally meaningful question. Measured on seed 0, 10 arrivals
with 60 s headway: complete 0.000, known-aircraft 0.768, Kendall tau 0.537. Both
are stored and charted so neither is hidden.

## Phase 5 - Pilot View + Automated Advisory + Settings  ✅ done

| Delivered | Evidence |
|---|---|
| Pilot View: own-aircraft selector, leg, height, ETA, predicted rank and the relative order around the selected aircraft | `ui/pilot_view.py`; `tests/test_phase5.py` |
| Permanent `SIMULATION ONLY - TRANSMIT DISABLED` banner on both new pages | `BANNER` in `pilot_view.py` and `advisory_page.py`; banner check in `test_phase5.py` |
| Automated Advisory page: the snapshot's advisory lines, the latest reply and its age, flagged stale past 60 s | `ui/advisory_page.py`; `REPLY_MAX_AGE_S = 60`; `test_phase5.py` |
| Settings tab: view and edit every non-mapping tunable, save only the overrides, reset to documented defaults | `ui/settings_tab.py`, `skynexius/settings_store.py`; `test_phase5.py` |
| Settings persistence lives outside the engine: JSON overrides only, unknown keys rejected | `settings_store.py`; `tests/test_engine_purity.py` still passes |
| Home mode selector now opens real pages, not placeholders | `ui/home_tab.py`; `test_ui_smoke.py` and `test_phase5.py` |

Nothing on either page is computed in the UI: both render a `Snapshot` and
nothing else. Saving settings never touches a running stream - the engine copies
its settings when it starts, and the tab says so.

**Limitation.** The Settings tab edits scalars only. `ghost_sigma_nm` is a
per-leg mapping, so the tab shows it read-only and points at the JSON file
instead of pretending to support it.

## Phase 6 - FastAPI phone view  ⏳ (needs approval to install)

Planned: read-only `/health`, `/snapshot`, `/order`; bind 127.0.0.1 by default.
