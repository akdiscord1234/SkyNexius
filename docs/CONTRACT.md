# Engine contract (Phase 1)

This file is the frozen interface between the decision engine, the traffic
sources and (from Phase 2) the UI. **If an interface has to change, this file is
edited first**, so a long session can re-anchor on it instead of re-reading the
code.

## Invariants

1. `skynexius/engine/**` imports no `PyQt6`, no `bluesky`, no `zmq`, no `socket`.
   Enforced by `tests/test_engine_purity.py`.
2. The engine receives **only** `(now_s, observations)`. There is no truth
   parameter, field or import path. Landing truth for scoring lives in
   `skynexius/engine/metrics.py` and is used **after** a run.
3. No transmit path exists anywhere. `sources/live_receiver.TRANSMIT_SUPPORTED`
   is `False` and no code path keys a radio.
4. Given the same seed, settings and observations, every stage is deterministic.
5. Advisory and alert text comes from the fixed templates in
   `engine/advisories.py`; none may contain: `cleared`, `follow`, `extend`,
   `number one`, `you must`, `hold`, `turn`.
6. Units are in the name of every field: `_nm`, `_ft`, `_kt`, `_s`, `_deg`,
   `_fpm`, `*_sigma_*`.

## Units

| Suffix | Meaning |
|---|---|
| `_nm` | nautical miles |
| `_ft` | feet above mean sea level unless `_agl_ft` |
| `_kt` | knots (ground speed unless `_speed_kt`) |
| `_s` | seconds, relative to the source's start time |
| `_deg` | degrees (WGS-84 for lat/lon, true for headings) |
| `_fpm` | feet per minute |

## Records (`engine/types.py`)

```python
Observation(track_id, received_at_s, source, lat_deg, lon_deg, alt_ft=0,
            gs_kt=0, trk_deg=0, vs_fpm=0, callsign='',
            leg_call=None, sigma_nm=0.05, on_ground=False)
# source: 'ADSB' | 'RADIO' | 'SIM' | 'REPLAY'
# RADIO: leg_call is set, lat_deg/lon_deg are NaN by contract (no position).
```

```python
Track(track_id, callsign, is_ghost, lat_deg, lon_deg, alt_ft, gs_kt,
      trk_deg, vs_fpm, sigma_nm, first_seen_s, last_seen_s,
      leg='UNKNOWN', leg_confidence=0.0, leg_hint=None,
      eta_s=None, eta_sigma_s=None, on_ground=False)
# leg in {ENTRY, DOWNWIND, BASE, FINAL, DEPARTURE, UNKNOWN}

OrderEntry(rank, track_id, callsign, eta_s, eta_sigma_s, confidence)
PairConfidence(a, b, p_a_before_b)        # p that a lands before b
Breakdown(breakdown_id, kind, severity, aircraft, t_s, gap_s=None,
          probability=None, explanation='', hint=None, observed_leg=None)
Advisory(advisory_id, kind, aircraft, text, severity, t_s, template)
Snapshot(t_s, tracks, order, pairs, breakdowns, advisories, landings,
         runway_free_at_s, counters)       # .to_dict() is JSON-ready
```

`breakdown_id` is stable for the same `(kind, aircraft)`; the UI acknowledges and
snoozes by that id.

## Source interface (`engine/source.py`)

```python
@dataclass(frozen=True)
class SourceMeta:
    kind: str; name: str; dataset_hash: str = ''; seed: int | None = None
    start_s: float = 0.0; end_s: float | None = None; path: str = ''
    notes: dict = {}

class TrafficSource(Protocol):
    meta: SourceMeta
    def start(self) -> None
    def observations(self, now_s: float) -> Sequence[Observation]
    def stop(self) -> None
    @property
    def finished(self) -> bool
```

`observations(now)` returns everything in `(previous_now, now]`. The clock is the
source's, never the wall clock, so a replay is reproducible.

## Engine (`engine/pipeline.py`)

```python
Engine(airport=None, settings=None, seed=0, primary_model='physics')
Engine.update(now_s: float, observations) -> Snapshot
Engine.predictions(tracks, now_s) -> {model_name: {track_id: Prediction}}
Engine.reset()
Engine.landings -> list[(callsign, t_s)]      # inferred from observations
Engine.runway_free_at_s -> float
```

Pipeline order: fusion -> classifier -> ETA -> order -> breakdowns -> advisories.
The ETA model receives the **freshly classified** track; using the raw track would
fall back to the straight-in assumption on the first update and to the previous
leg for one cycle after every leg change.

## Models (`engine/models/base.py`)

```python
@dataclass(frozen=True)
class Prediction:
    eta_s: float | None; sigma_s: float | None

class Predictor(Protocol):
    name: str; label: str; description: str
    def predict(track, geometry, settings, now_s) -> Prediction
```

Registry: `physics`, `rules`, `fcfs`, `ml`. The ML model predicts
`log(true_time / physics_time)` and loads its artifact lazily; with no artifact
it raises a clear `FileNotFoundError` and the Model Testing tab keeps its
checkbox disabled. Training lives outside the engine (`skynexius/train.py`),
labels come from the stored observed landings (`truth_landings`), and the split
is by dataset group, never by frame.

On final, when the current ground speed is above the approach speed, the physics
model assumes constant deceleration to `final_speed_kt` over the remaining path:
`t = 2 * path / (v + v_final)`. Set `model_final_deceleration=False` to
reproduce the earlier constant-speed results.

## Scoring definitions (`engine/metrics.py`)

* **changed pair** - an *unordered* pair of aircraft whose relative order
  differs between two orders (`order.changed_pairs`); one adjacent swap is one
  changed pair.
* **actual pairs** - `changed_pairs(first predicted order, observed order)`.
* **alert pairs** - breakdowns of kind `spacing`/`order`, stored as the sorted
  pair of callsigns.
* **breakdown precision/recall** - `|alert ∩ actual| / |alert|` and
  `|alert ∩ actual| / |actual|`.
* **accuracy** - mean over frames with at least two known aircraft; exact when
  the predicted order equals the whole observed order, and
  `landing_order_accuracy_common` when restricted to the aircraft present in
  both. `frames` is that denominator and `frames_total` the whole run.

## Stage contracts

**Fusion** — a radio call never moves a measured track; it adds `leg_hint` or
creates a ghost placed at the middle of that leg. A ghost is promoted when a
measurement of the same callsign is inside `fusion_gate_sigma * ghost_sigma`.
**One aircraft identity means one track:** after expiry, tracks are grouped by
callsign and reduced to one - measured beats ghost, then the freshest wins, then
`track_id` breaks the tie. Dropped duplicates are counted as
`identity_conflicts`, and the dropped ghost's leg call is transferred when the
kept track has no newer hint. Measured tracks expire after `adsb_timeout_s`,
ghosts after `ghost_ttl_s`. The display cap prefers measured and fresh tracks.

**Classifier** — scores every leg by (distance to the leg segment) + (heading
error × 0.010 nm/deg). A new leg needs `leg_confirm_updates` consecutive updates;
a candidate under `leg_confirm_confidence` is not counted at all.

**Order** — Monte-Carlo over Normal(ETA, sigma), `mc_draws` draws, reseeded from
the run seed per update. Reports rank probability and P(A before B). `flips` is
the Kendall distance from the previous order.

**Breakdown** — kinds `spacing`, `order`, `runway`, `report`; severities
`info`/`caution`/`warning`. An alert becomes active after `escalate_updates`
consistent updates and stays active - even while its severity drops - until it
has had no supporting candidate for `deescalate_updates` consecutive updates. A
severity change in either direction needs `escalate_updates` consistent
updates; `warning_cooldown_s` only suppresses re-notification, never presence.

**Advisories** — fixed templates only. `safe_token()` strips characters and
forbidden substrings from callsigns before substitution.

## Snapshot consumers

| Consumer | Reads | Never reads |
|---|---|---|
| Home tab (Phase 2) | `Snapshot`, `SourceMeta` | simulation truth objects; it never builds a source or computes an ETA |
| Model Testing (Phase 3) | `Snapshot` + `RunRecord` | truth during a run |
| Statistics (Phase 4) | SQLite only | engine objects |
| Phone API (Phase 6) | `Snapshot.to_dict()` | anything else |
