# SkyNexius — How to Use the Program

**Applies to:** SkyNexius 0.2.0 (engine v0.2.0, schema v2)

**Audience:** airport staff, project reviewers and anyone running the desktop app

**Read this first:** SkyNexius is a *receive-only, advisory-only* traffic-awareness
station for a non-towered field. It predicts the landing order pilots are forming
and warns when that order looks like it will break down. It never instructs a
pilot, never issues a clearance and never transmits.

---

## 1. What the program does

SkyNexius watches traffic around one non-towered field (N57 New Garden by
default, KBTP Pittsburgh/Butler is also configured), works out which aircraft are
on ENTRY, DOWNWIND, BASE or FINAL, estimates each aircraft's time to the runway
threshold with an uncertainty, and from that produces:

| Output | Where you see it |
|---|---|
| A map of the runway, the pattern and every aircraft (plus radio-only "ghosts") | Home tab, left panel |
| The predicted landing order with a confidence per aircraft | Home tab, order strip |
| Alerts when spacing, order, runway occupancy or a radio call is about to break down | Home tab, alerts panel and pop-up |
| "Said vs. happening" (what the radio said vs. what the track shows) | Home tab, lower table |
| Operational counters (updates, landings inferred, ghosts promoted, flips) | Home tab, lower grid |
| A one-aircraft view for a pilot | Home → Mode: Pilot View |
| The informational advisory lines the engine would emit | Home → Mode: Automated Advisory |
| Scored experiments (accuracy, precision/recall, lead time, flips) | Model Testing tab |
| Charts over all saved runs | Historical Statistics tab |
| Engine tunables you can change and save | Settings tab |

## 2. What the program never does

These are enforced in the code, not just by policy:

* **It never transmits.** There is no transmitter code path;
  `sources/live_receiver.TRANSMIT_SUPPORTED` is `False` and live reception itself
  is still a stub (it raises `NotImplementedError` when started).
* **It never instructs.** Advisory text comes from fixed templates in
  `engine/advisories.py`. The phrases `cleared`, `follow`, `extend`,
  `number one`, `you must`, `hold` and `turn` can never appear.
* **It never invents a number.** A panel with no stored results says
  `No data yet - run Model Testing` instead of showing a zero.
* **It never uses simulation truth while predicting.** Truth is only used after
  a run, to score it. The engine's only input is the observation stream.

> The pages in the Home tab are marked **SIMULATION ONLY – TRANSMIT DISABLED**
> where they face a pilot. The Home tab's stream is the deterministic pattern
> simulation, observed through a sensor model (ADS-B coverage, noise, dropouts,
> radio calls). It is not live traffic yet.

---

## 3. Before you start

### 3.1 Interpreter and dependencies

Use the project virtual environment. Every command in this guide assumes:

```
C:\Users\kavet\anaconda3\envs\skynexius\python.exe
```

Install the runtime requirements once:

```powershell
cd C:\Users\kavet\PycharmProjects\SkyNexius
C:\Users\kavet\anaconda3\envs\skynexius\python.exe -m pip install -r requirements.txt
```

`requirements.txt` contains `numpy`, `PyQt6`, `matplotlib` and `scikit-learn`.
`requirements-optional.txt` (`fastapi`, `uvicorn`) is only for the planned
phone-view phase and is not needed by the desktop app.

### 3.2 Configuration you might care about

| Item | Value / location |
|---|---|
| Default airport | `N57` — runway 24, CTAF 123.05, field elevation 435 ft |
| Second airport | `KBTP` — runway 08, CTAF 123.05 (the field TrajAir was recorded at) |
| Saved runs database | `data\skynexius.sqlite3` |
| Saved engine settings | `data\settings.json` (created on first save; absent = defaults) |
| ML model artifact | `data\models\default.joblib` (absent until you train one) |
| Exported reports | wherever you point the Export dialogs, suggested `data\exports\` |
| Recorded traces | `data\traces\*.csv` |
| TrajAir dataset | `data\trajair\**` (downloaded by the user, gitignored) |

### 3.3 Check that the project is healthy (optional)

```powershell
C:\Users\kavet\anaconda3\envs\skynexius\python.exe tests\run_all.py
```

This runs every test file in a separate process and prints a PASS/FAIL line per
file plus a summary.

---

## 4. Starting the application

```powershell
C:\Users\kavet\anaconda3\envs\skynexius\python.exe -m skynexius.ui
```

A dark window opens with four tabs and a status bar:

```
+---------------------------------------------------------------+
| Home | Historical Statistics | Model Testing | Settings        |
+---------------------------------------------------------------+
|                                                                |
|   (tab content)                                                |
|                                                                |
+---------------------------------------------------------------+
| RECEIVE ONLY - ADVISORY ONLY          N57 rwy 24 - CTAF 123.05 |
+---------------------------------------------------------------+
```

* The left status-bar text **RECEIVE ONLY - ADVISORY ONLY** is permanent.
* The right status-bar text shows the configured airport, active runway and CTAF.
* Closing the window stops both background workers
  (`Home` stream and `Model Testing` run) before the application quits.

---

## 5. Five-minute quick start

1. Start the app (section 4). The **Home** tab is already selected and the
   Airport Staff page is showing.
2. Press **Start simulation** in the top row. Status changes to
   `starting simulation - receive only` and then to the simulated clock
   (`simulated 00:07 / 30:00 - receive only`).
3. Within a second the map fills with aircraft, the order strip lists who lands
   first, and the counters start moving.
4. Watch the top-right **age** label. While the stream runs it reads
   `data 0.2 s old` in green. If it turns amber and says
   `STALE: no data for N s`, the picture on screen is frozen: treat it as
   history, not as live data.
5. Change **Mode** to `Pilot View`, pick your callsign in *Own aircraft* and
   read that aircraft's leg, ETA, predicted rank and the order around it. Switch
   to `Automated Advisory (simulation only)` to see the advisory lines.
6. Switch back to `Airport Staff` and press **Stop** when you are done.

A default run is 30 simulated minutes (1800 s) with an aircraft every 90 s. The
stream is paced at about 40× real time (one simulated second per 25 ms), so a
full run takes roughly 45 seconds of wall-clock time. Snapshots are pushed to
the window every 5 simulated seconds, which keeps repainting at a few hertz.

---

## 6. The Home tab (Airport Staff)

The top row is shared by all three pages:

| Control | What it does |
|---|---|
| **Mode** | Switches between `Airport Staff`, `Pilot View`, `Automated Advisory (simulation only)` |
| **Start simulation** | Starts the background stream (`StreamWorker`): 1800 simulated seconds, seed 0, 90 s headway |
| **Stop** | Asks the worker to stop at the next tick and waits up to 3 s for the thread |
| Status text | `idle`, `starting`, simulated clock, `finished - N updates, M landings`, or `error: ...` |
| Age label | Age of the last snapshot in wall-clock seconds, or `STALE` |

### 6.1 The map

The map is drawn by the application itself (no simulator radar) with exactly the
geometry the engine uses, so what you see cannot disagree with what the model
sees.

| Element | Appearance | Meaning |
|---|---|---|
| Runway | Grey rectangle with centre line | Real threshold, true heading and length (3693 × 50 ft at N57) |
| Pattern legs | Faint polylines | The four legs the classifier reasons about: ENTRY, DOWNWIND, BASE, FINAL |
| Measured track | Solid arrow with a callsign label | Position reported by ADS-B / replay / the simulator's sensor model; the label also carries altitude, ground speed and the classified leg |
| Radio-only ghost | Dashed circle of growing size | A callsign that called a leg but has no position yet; the circle is its uncertainty |
| Rank badge | Number next to an aircraft | Its place in the predicted landing order |
| STALE badge | Amber text | No fresh snapshot; the drawing is no longer current |

### 6.2 Predicted landing order strip

Columns: `#`, `Callsign`, `ETA [s]`, `+/- [s]`, `Confidence`, `Gap [s]`.

* `ETA [s]` is the predicted time to the runway threshold, in simulated seconds
  from the source's start.
* `+/- [s]` is the 1-sigma uncertainty of that ETA. A small gap with a large
  `+/-` means the two aircraft are effectively a coin toss.
* `Confidence` is the Monte-Carlo probability that this aircraft lands exactly at
  the rank shown. Colour: green ≥ 0.80, amber ≥ 0.60, red below.
* `Gap [s]` is the ETA difference to the aircraft above; the first row is blank.
* The status line above the table reads e.g.
  `4 aircraft - next N12345 in 96 s`.

### 6.3 Alerts panel

The panel has a one-line banner, an alert table (`Time`, `Severity`,
`Aircraft`, `Alert`, `State`) and two buttons.

| Severity | Means |
|---|---|
| `info` | Something worth knowing (e.g. two ranks are nearly a coin toss) |
| `caution` | Predicted spacing is inside the warning margin, or the radio call and the track disagree |
| `warning` | The predicted gap is already below the minimum, or the runway will still be occupied |

Behaviour:

* A **warning** raises one pop-up and one system beep per alert identity. The
  pop-up closes itself after 8 seconds and is marked *Advisory only. The pilot in
  command decides.*
* Everything else goes to the non-blocking banner, which always shows the most
  severe active non-warning alert.
* Select a row and press **Acknowledge** (state becomes `acked`) or
  **Snooze 60 s** (state becomes `snoozed` for 60 simulated seconds). A new alert
  with a different identity is never hidden by an earlier acknowledgement.
* An alert that has had no supporting candidate for 10 updates is removed from
  the list.

The engine applies hysteresis before anything reaches this panel: an alert must
be supported for 2 consecutive updates to appear, and for 10 consecutive updates
to clear, and a warning is not re-raised within 30 s.

### 6.4 Said vs. happening

One row per aircraft that has made a radio call: `Callsign`, `Radio leg`,
`Track leg`, `Agree`. When the radio says "downwind" but the geometry looks like
BASE, the row shows `no` in amber — and the engine raises a `report` alert.

### 6.5 Operations counters

| Counter | Meaning |
|---|---|
| Updates | Engine updates processed |
| Landings inferred | Touchdowns detected from observations (not from truth) |
| Radio ghosts | Ghost tracks created from leg calls with no position |
| Ghosts promoted | Ghosts that later matched a measured track |
| Identity conflicts | Duplicate callsigns collapsed into one track |
| Order flips | Pairwise order changes since the previous update |
| Alert updates | Breakdowns reported in the latest snapshot |

---

## 7. Pilot View

Choose `Mode → Pilot View`. The page carries a permanent
`SIMULATION ONLY - TRANSMIT DISABLED` banner and is strictly read-only.

1. Pick a callsign in the **Own aircraft** list (it is filled from the tracks in
   the current snapshot).
2. The stat grid shows: leg, leg confidence, ETA to threshold, ETA ±, predicted
   rank, aircraft ahead, distance to threshold, height above field, ground speed
   and altitude MSL.
3. The table below lists the whole predicted order: `#`, `Callsign`, `Leg`,
   `ETA [s]`, `+/- [s]`, `Relative` (`you` / `ahead` / `behind`). Your row is
   green; aircraft ahead of you are amber.
4. If the stream stops feeding snapshots, a `STALE - no data for N s` label
   appears above the table.

## 8. Automated Advisory (simulation only)

Choose `Mode → Automated Advisory (simulation only)`. This page shows exactly
what the engine emits, nothing more:

* **LATEST INFORMATIONAL REPLY** — the newest advisory line, with the age of that
  reply. Older than 60 simulated seconds is marked `STALE` in amber.
* The fixed note *Information only - never an instruction, never a clearance.
  The pilot in command decides.*
* **ADVISORIES THIS UPDATE** — a table of `Time [s]`, `Severity`, `Aircraft`,
  `Advisory` for every advisory in the latest snapshot (up to `advisory_limit`,
  default 4 order advisories plus one per breakdown).

Example lines you will see:

```
N57ABC: predicted number 1 to land
N57DEF: predicted number 3 behind N57ABC
N57123: traffic advisory, N57ABC ahead, predicted gap 48 seconds
N57456: traffic advisory, order with N57DEF may change, probability 0.61
N57999: traffic advisory, runway occupied, predicted arrival in 12 seconds
```

## 9. The Model Testing tab

This tab runs experiments and saves scored runs. Nothing here changes the Home
tab's live view.

### 9.1 Configure

| Control | Meaning |
|---|---|
| **Dataset** | `Pattern simulation (no file)` plus every readable `*.csv` found directly under `data\trajair\` and `data\traces\`. **Refresh** rescans. A file that cannot be loaded is not offered at all. |
| **Models** | `Physics predictor` (default), `Rules reference`, `FCFS reference`, `ML predictor (GBM)` |
| **Seeds** | 1–5 seeds per model; each *(model, seed)* pair is one run |
| **Sim minutes** | 1–60 minutes of simulated traffic (only used by the simulation dataset) |
| **Run experiment** | Starts the queue in a background thread |
| **Cancel** | Stops the queue and the running experiment; nothing half-finished is saved |

The `ML predictor (GBM)` checkbox stays disabled until a trained artifact exists
at `data\models\default.joblib`. Train one with the CLI (section 11.5); its
tooltip says so too.

Datasets are only discovered one directory level deep (no recursion), and only
`*.csv` files are considered.

### 9.2 Watch the run

The progress bar advances with simulated time, and the status line names the
model and seed being run. Each finished run is written to SQLite and gets a run
number. A cancelled or failed run is never saved, so a half experiment can never
become a row that later charts read.

### 9.3 Read the results

The run table lists `Run`, `Model`, `Seed`, `Status`, `Frames`, `Accuracy`,
`Recall`. Select a row and the report pane shows the stored provenance and every
stored metric. Values below are from one saved simulation run; yours will differ:

```
run #7  2026-11-29T14:03:11+00:00
source        pattern simulation (SIM)
seed          0   model physics
engine        0.2.0  commit -
status        ok  frames 1800  hours 0.50
  landing_order_accuracy           0.000 fraction
  landing_order_accuracy_common    0.768 fraction
  kendall_tau                      0.537 tau
  breakdown_precision              1.000 fraction
  breakdown_recall                 0.500 fraction
  warning_lead_time_s             62.000 s
  false_alerts_per_hour            0.000 per_hour
  order_flips_per_minute           0.700 per_minute
landings      10
alerts        3
aircraft      10
```

A run whose dataset has no observable landing order stores
`status = no_truth`, no metric rows, and the note
`no observed landing order: accuracy metrics unavailable`.

### 9.4 Export

With a row selected, **Export CSV** writes the provenance, metrics with units and
the counts; **Export PNG** writes a bar chart of the stored fraction metrics.
Both exports read only the stored report, so a metric that was not stored cannot
appear in either file.

### 9.5 Replay stored frames

The bottom panel replays the exact frames of the selected run through the same
map widget: **Play/Pause**, a slider over the frames, and a speed selector
(`1x`, `2x`, `4x`). No engine runs during a replay and no number is recomputed.

---

## 10. The Historical Statistics tab

Every number on this page is read from saved runs in `data\skynexius.sqlite3`;
nothing is recomputed and no simulation runs here. The tab refreshes itself every
time you switch to it, and there is a manual **Refresh** button.

| Panel | Shows |
|---|---|
| Landing order accuracy and Kendall tau | Mean per model of the complete-order accuracy, the known-aircraft accuracy and Kendall's tau, with `n` = runs behind each bar |
| Breakdown precision and recall | Mean per model, from stored alert pairs |
| Warning lead time and false alerts per hour | Bars for lead time, line for false alerts/hour |
| Arrivals and departures by period | Landings and `DEPARTURE` legs per stored run, grouped by the **Period** selector (`day`, `week`, `month`, `all`) |
| Conflicts vs. advisory adoption – simulation results | The A/B adoption simulation (0/25/50/75/100 %), explicitly labelled as simulation |
| Per-aircraft summary | Callsign, runs, landings, best rank, worst rank |

An empty panel shows exactly `No data yet - run Model Testing`. The summary line
above the charts names the runs, models and metrics behind the numbers, and warns
when no run with observed truth has been scored yet.

## 11. The Settings tab

The tab edits the *saved* engine tunables. It writes a small JSON file
(`data\settings.json`) containing only values that differ from the documented
defaults, and it never touches a running stream: the engine copies its settings
when it starts, so a saved change applies to the next run. The tab says so in
plain words.

* **Save** — validates every edited value as a number, writes the overrides and
  reports how many changes were saved.
* **Reset to defaults** — deletes the saved file and reloads the documented
  defaults.
* `ghost_sigma_nm` is a per-leg mapping, so it is shown read-only with the note
  *per-leg table, edit the JSON file directly*.

The tunables you are most likely to change:

| Setting | Default | Effect |
|---|---|---|
| `pattern_altitude_agl_ft` | 1000 | Pattern altitude used for the altitude-above-field maths |
| `pattern_downwind_nm`, `pattern_offset_nm`, `pattern_entry_nm`, `pattern_final_nm` | 1.4 / 0.9 / 1.5 / 0.8 | Pattern size; changes the geometry the map draws and the engine uses |
| `pattern_speed_kt`, `final_speed_kt`, `slow_speed_kt`, `min_speed_kt` | 90 / 70 / 65 / 40 | Speed envelope used by the physics ETA |
| `leg_confirm_updates`, `leg_confirm_confidence` | 2 / 0.5 | Classifier hysteresis |
| `speed_sigma_kt`, `eta_bias`, `eta_floor_s`, `eta_distance_sigma_s_per_nm` | 6 / 0.05 / 4 / 1.5 | ETA uncertainty model |
| `model_final_deceleration` | `True` | Constant-deceleration ETA on final (set `False` to reproduce the older constant-speed numbers) |
| `mc_draws`, `max_order_aircraft` | 2000 / 20 | Monte-Carlo order resolution and how many aircraft are ranked |
| `min_gap_s`, `warn_margin_s`, `runway_occupancy_s` | 60 / 15 / 35 | Spacing minimum, warning margin, runway occupancy after a landing |
| `order_probability_min` | 0.75 | Below this, an adjacent pair is reported as unstable |
| `escalate_updates`, `deescalate_updates`, `warning_cooldown_s` | 2 / 10 / 30 | Alert hysteresis and re-notification window |
| `landing_radius_nm`, `landing_height_ft`, `landing_dedup_s` | 0.25 / 400 / 300 | How a touchdown is inferred from observations |
| `truth_radius_nm`, `truth_height_ft` | 1.0 / 200 | Scoring truth only, after a run |
| `advisory_limit` | 4 | How many aircraft get an order advisory per update |

Values marked *placeholder* in `engine/config.py` are engineering estimates, not
validated operational numbers.

## 12. Command-line reference

Every command uses the project interpreter and runs from the repository root.

```powershell
C:\Users\kavet\anaconda3\envs\skynexius\python.exe -m skynexius.cli <command> [options]
```

### 12.1 `sim` — run the pattern simulation headlessly

```powershell
python -m skynexius.cli sim --minutes 12
python -m skynexius.cli sim --minutes 12 --seed 3 --headway 60 --adsb-fraction 0.5
python -m skynexius.cli sim --minutes 12 --save --db data\skynexius.sqlite3
python -m skynexius.cli sim --minutes 2 --json
```

| Option | Default | Meaning |
|---|---|---|
| `--minutes` | 10 | Simulated duration |
| `--seed` | 0 | Seed for the simulation and the sensor model |
| `--headway` | 150 | Seconds between successive arrivals |
| `--step` | 1.0 | Seconds per engine update |
| `--adsb-fraction` | 0.5 | Fraction of aircraft equipped with ADS-B Out |
| `--airport` | `N57` | `N57` or `KBTP` |
| `--json` | off | Print the result dict as JSON |
| `--save` | off | Store the finished run |
| `--db` | `data\skynexius.sqlite3` | Database path |

### 12.2 `replay` — replay a trajectory CSV

```powershell
python -m skynexius.cli replay --file data\traces\n57_trace.csv
python -m skynexius.cli replay --file <day>\1.csv --start-s 3600 --duration-s 1800
```

`<day>` is one raw TrajAir day directory, for example
`data\trajair\7days1\raw_data\09-18-20_adsb`.

Same options as `sim` for `--seed`, `--step`, `--airport`, `--json`, `--save`,
`--db`, plus `--start-s` and `--duration-s` to clip the replay. The loader accepts
TrajAir raw day files, the project's trace format and generic CSV column names;
a missing required column (`time`, `callsign`, `lat`, `lon`) is an error, and an
unparsable row is skipped rather than zeroed.

### 12.3 `runs` and `report` — inspect stored results

```powershell
python -m skynexius.cli runs --limit 20
python -m skynexius.cli report --run 7
```

`runs` prints one line per saved run; with no rows it prints
`No data yet - run Model Testing`. `report` prints the stored provenance,
metrics with units and the counts for one run.

### 12.4 `train-ml` — train the GBM predictor

```powershell
python -m skynexius.cli train-ml --out data\models\default.joblib --seed 0 --holdout 0.3
```

Labels come from stored observed landings (`truth_landings`), features from
`engine/features.py`, and the split is by dataset group, never by frame. It
refuses thin data (fewer than 200 samples or fewer than 2 groups) and prints
`cannot train: ...` instead of writing an artifact. After training, the ML
checkbox in Model Testing becomes enabled.

### 12.5 `adopt` — adoption A/B simulation

```powershell
python -m skynexius.cli adopt --seed 7 --arrivals 120 --save
```

Prints the conflict count at 0/25/50/75/100 % adoption, labelled
`"label": "simulation results"`. With `--save` the level table is stored so the
Statistics tab can chart it.

---

## 13. Where the files live

| Path | Contents | Safe to delete? |
|---|---|---|
| `data\skynexius.sqlite3` | Saved runs, frames, metrics, alerts, landings | Yes — you lose the statistics history |
| `data\settings.json` | Only your overridden engine settings | Yes — defaults return |
| `data\models\default.joblib` | Trained ML artifact | Yes — the ML checkbox disables again |
| `data\exports\` | Default suggestion for CSV/PNG exports | Yes |
| `data\traces\*.csv` | Recorded trajectory traces used by replay | Keep |
| `data\trajair\` | TrajAir dataset (downloaded separately, gitignored) | Keep |

## 14. Troubleshooting

| Symptom | Cause | What to do |
|---|---|---|
| `No data yet - run Model Testing` everywhere in Statistics | No run with stored metrics | Run an experiment in **Model Testing**, or `cli sim --save` |
| A run shows `status no_truth` | The dataset had no observable landing order (e.g. a very short clip) | Use a longer clip or the simulation; nothing is invented |
| ML checkbox greyed out | No artifact at `data\models\default.joblib` | `cli train-ml` on a database with enough scored runs |
| `cannot train: ...` | Fewer than 200 samples or fewer than 2 dataset groups | Save more runs on more datasets |
| Dataset missing from the selector | Not a `*.csv` directly under `data\trajair\` or `data\traces\`, or it failed to load | Move the file, fix the columns (`time`, `callsign`, `lat`, `lon` minimum), press **Refresh** |
| `STALE: no data for N s` | Stream stopped, failed or is starved | Press **Stop**, then **Start simulation**; a frozen picture must never be read as live |
| Age label stuck at `stream idle` | The worker finished or was stopped | Restart, or replay a saved run in Model Testing |
| `error: ...` in the status line | The worker raised; the message names the exception | Fix the cause (usually a dataset or settings problem) and restart the run |
| Pop-up never appears | Pop-ups are disabled (`popups_enabled=False` in code/tests) | Only warnings pop up, and only when enabled; the banner and table still work |
| Application does not start | PyQt6 missing or a non-GUI session | `pip install -r requirements.txt`; run it from a desktop session |
| `airport KBTP is not configured` | Unknown `--airport` value | Use `N57` or `KBTP` |

## 15. What the numbers mean

| Term | Meaning |
|---|---|
| ETA | Predicted seconds from the source start to the runway threshold |
| ± (sigma) | 1-sigma uncertainty of the ETA; bigger means less certain |
| Confidence | Probability (0–1) that the aircraft lands exactly at the rank shown |
| Gap | ETA difference between two adjacent aircraft in the order |
| Order accuracy (complete) | Fraction of updates where the *whole* eventual order was predicted exactly — structurally near zero on a live stream, because only part of the eventual traffic is airborne at any moment |
| Order accuracy (known aircraft) | The meaningful one: the relative order of the aircraft the station already knows about |
| Kendall tau | Rank correlation between predicted and observed order |
| Breakdown precision / recall | Of the pairs you warned about, how many really changed / of the pairs that changed, how many you warned about |
| Warning lead time | Seconds between the first warning on a pair and the later landing |
| False alerts per hour | Alerts with no corresponding order change, per hour of simulated time |
| Order flips per minute | Pairwise order changes per minute — a stability measure |

## 16. Limits and safety — read before quoting any result

* **Not operational.** Nothing in this project is approved, validated or
  certified for real traffic. Every tunable marked *placeholder* in
  `engine/config.py` is an engineering estimate.
* **The Home tab runs the simulation**, not live ADS-B. `sources/live_receiver.py`
  is a receive-only stub whose `start()` raises `NotImplementedError`.
* **Pilot-facing pages are simulation-only** and carry a permanent
  `SIMULATION ONLY - TRANSMIT DISABLED` banner.
* **TrajAir caveats:** a metric should only be quoted together with the saved run
  that produced it; the loader's landing detection is an inference from the
  dataset, not a label.
* **Adoption numbers are a simulation** and are always labelled
  `simulation results`.
* **Results from engine v0.1.0 are not comparable** with v0.2.0: ETAs, alert
  timing and scoring all changed.

For the internals behind all of this, read `docs/HOW_IT_WORKS.md`,
`docs/ARCHITECTURE.md`, `docs/CONTRACT.md` and `docs/ASSUMPTIONS.md`.





