# Assumptions ledger

Every number the engine uses, with its unit and its status. **Status meanings:**

* **sourced** – taken from published data (FAA airport data, AC 90-66C, POH);
* **derived** – computed from the airport geometry;
* **placeholder** – an engineering choice, *not* validated; it must not be
  quoted as an operational value;
* **to measure** – a gap that a dataset is supposed to fill.

## Airport (N57 New Garden, Toughkenamon PA)

| Value | Unit | Status |
|---|---|---|
| Reference position 39.8305125, -75.7697536 | deg | sourced (FAA) |
| Field elevation 435.2 | ft MSL | sourced (FAA) |
| Runway 24 threshold 39.834051, -75.765046, heading 226.0 | deg | sourced (FAA) |
| Runway 06 threshold 39.826974, -75.774461, heading 46.0 | deg | sourced (FAA) |
| Runway length 3693 x 50 | ft | sourced (FAA) |
| CTAF 123.050, no ground/tower/ATIS | MHz | sourced (FAA) |

KPHL and its TWR/GND/ATIS frequencies were removed from this build.

## Pattern (AC 90-66C / C172S POH)

| Value | Unit | Status |
|---|---|---|
| Pattern altitude 1000 | ft AGL | sourced (AC 90-66C) |
| Downwind offset 0.9, downwind length 1.4, entry 1.5, final 0.8 | nm | placeholder |
| Downwind/base speed 90, final 70, minimum 40 | kt | sourced (POH) / placeholder |
| Glide path 318 | ft/nm | derived (3°) |
| Runway occupancy 35 | s | placeholder |
| Minimum final gap 60 | s | placeholder |
| Warning margin 15 | s | placeholder |
| Go-around / pattern radius (UI) 0.8 / 6.0 | nm | placeholder |

## Sensor model (`sources/sensor.py`)

| Value | Unit | Status |
|---|---|---|
| ADS-B equipage fraction 0.5 | – | placeholder |
| ADS-B position sigma 0.05 | nm | to measure |
| Altitude / speed / track noise 25 / 2 / 2 | ft, kt, deg | placeholder |
| Per-update dropout 5 | % | placeholder |
| Silent aircraft 10 | % | placeholder |
| Leg call probability 85 | % | placeholder |
| Step-on window 3 | s | placeholder |

## Fusion (`engine/fusion.py`, `engine/config.py`)

| Value | Unit | Status |
|---|---|---|
| Ghost sigma: entry / downwind / base / final 1.0 / 0.8 / 0.4 / 0.4 | nm | derived from leg length |
| Ghost sigma growth 0.05 | nm/s | placeholder |
| Ghost TTL 45, ADS-B timeout 10 | s | placeholder |
| Association gate 2 | sigma | placeholder |
| Track radius 12 | nm | placeholder |
| Max tracks 50 | – | engineering limit |
| Identity: one track per callsign | – | measured beats ghost, then freshest; dropped duplicates counted as `identity_conflicts` |

## Leg classifier

| Value | Unit | Status |
|---|---|---|
| Heading penalty 0.010 | nm/deg | placeholder |
| Confirm 2 consecutive updates, minimum confidence 0.5 | – | placeholder |
| Overflight rejected above pattern + 800 | ft | placeholder |
| Landing-imminent shortcut: 0.3 nm and 400 ft | nm, ft | placeholder |
| Unknown traffic assumed straight-in | – | documented assumption |

## Time to threshold (physics model)

| Value | Unit | Status |
|---|---|---|
| Speed forecast sigma 6 | kt | placeholder |
| Path/leg model bias 5 | % of ETA | placeholder |
| ETA sigma floor 4 | s | placeholder |
| ETA sigma distance term 1.5 | s/nm | placeholder |
| Final speed floor 70, pattern cap 140 | kt | placeholder |
| Final deceleration: constant from the current speed to the approach speed, `t = 2·path/(v+v_final)` | – | modelling choice, `model_final_deceleration` |
| Departures get no ETA | – | by contract |

## Order and confidence

| Value | Unit | Status |
|---|---|---|
| Monte-Carlo draws 2000 | – | engineering choice |
| Up to 20 aircraft ranked at once | – | engineering limit |
| ETA errors assumed independent | – | simplifying assumption: for a shared disturbance it makes pairwise confidence **slightly conservative** (the difference variance is over-stated), not optimistic |
| No calibration of confidence against observed outcomes | – | to measure (Phase 3 reliability check) |
| Flips = changed pairs (Kendall distance) per update | – | definition |

## Breakdown detector

| Value | Unit | Status |
|---|---|---|
| Order probability threshold 0.75 | – | placeholder |
| Escalate 2, de-escalate 10 updates | updates | placeholder |
| Warning cooldown 30 | s | UX choice |

## ML ETA model (`skynexius/train.py`, `engine/models/ml.py`)

| Value | Unit | Status |
|---|---|---|
| Target: `log(observed time to threshold / physics time to threshold)` | – | design choice (physics stays the baseline) |
| Features: distance, path, gs, AGL, height above glide, heading error, lateral offset, vs, sigma, ghost flag, leg one-hot (14) | – | operational-only; no truth, no frame index |
| Training labels from `truth_landings` (observed), never from inferred landings | – | by construction |
| Split: whole dataset groups (`dataset_hash`), holdout 0.3 | – | no frame/day leakage |
| Minimum 200 samples and 2 groups, else refuse and write nothing | – | engineering floor |
| GBM: 200 trees, depth 2, learning rate 0.05, subsample 0.8, fixed seed | – | deliberately shallow |
| Residual sigma used as an uncertainty floor alongside the physics sigma | – | placeholder |

## Adoption A/B simulation (`skynexius/adoption.py`)

The Statistics tab's adoption panel is a **simulation**, and it says so. It
models only the final-approach spacing decision, so its numbers describe the
model, not the airport.

| Value | Unit | Status |
|---|---|---|
| Planned spacing = minimum gap + 15 s buffer | s | placeholder |
| Timing error, unassisted aircraft sigma 18 | s | placeholder |
| Timing error, assisted aircraft sigma 4 | s | placeholder |
| Conflict = adjacent threshold gap below the engine minimum gap (60) | s | definition |
| 120 arrivals per replicate, same seed at every adoption level | – | paired design |

The model assumes advisory use reduces spacing timing error and nothing else;
it does not simulate pilot response delay, radio congestion or go-arounds. A
conflict count from this model must never be quoted as an observed conflict
rate.

## Landing detection and scoring

| Value | Unit | Status |
|---|---|---|
| Landing: 0.25 nm, 400 ft AGL | nm, ft | placeholder |
| Landing de-duplication 300 | s | derived (one circuit) |
| Truth: 1.0 nm, 200 ft AGL or on-ground | nm, ft | carried over from v1, to validate |
| Breakdown pairs are unordered; recall denominator = changed pairs | – | definition (v0.1.1) |
| Replay downsampling 1 | Hz | placeholder |
| Replay ground rows dropped | – | documented assumption |
| Replay radius 12 | nm | placeholder |
| Simulation scoring grades only observable aircraft (ADS-B or radio) | – | definition |
| `landing_order_accuracy` = complete eventual order matched exactly | – | definition |
| `landing_order_accuracy_common` = relative order among predicted aircraft | – | definition, the meaningful one for a live stream |
| Breakdown precision counts only alerts whose pair actually swapped | – | definition; a legitimate spacing warning on a pair that never swaps is therefore scored as a false alert, so precision under-reads on well-behaved traffic |

## Known limitations (Phase 1, v0.1.1)

1. **No TrajAir dataset exists on this machine.** The loader and the replay are
   implemented and tested against a synthetic TrajAir-shaped CSV and the two
   recorded N57 traces, but no TrajAir metric can be reported until a day CSV is
   placed in `data/trajair/`. The CLI prints `status: no_truth` rather than a
   number.
2. The bundled 3-minute N57 traces are dominated by airliners transiting at
   FL390, not pattern traffic; they are a smoke test, not evidence.
3. Landing truth in TrajAir is inferred (no labels in the dataset).
4. Pairwise confidence is **uncalibrated**. Independence is conservative for a
   shared disturbance, but individual pilot/aircraft error is only represented
   by the ETA sigma and has not been measured.
5. Final-approach deceleration is a constant-deceleration assumption, not
   measured; it replaces the earlier constant-speed error of up to ~40 %.
6. Two genuinely different aircraft broadcasting the same callsign are merged
   into one identity (counted as `identity_conflicts`).
7. Simulation motion is constant-speed along straight legs (no turn dynamics),
   and simulated radio calls always report the true leg.
8. `sources/live_receiver.py` is a stub; no live data path exists yet.
