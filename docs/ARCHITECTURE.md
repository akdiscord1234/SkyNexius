# Architecture

SkyNexius is a receive-only, advisory-only traffic-awareness station for a
non-towered field. It predicts the landing order pilots are forming and warns
before that order breaks down. It never instructs and never transmits.

```
Observations ─► Fusion ─► Leg classifier ─► ETA (mean, sigma) ─► Order
                                                                   │
   advisory text ◄─ Advisories ◄─ Breakdown detector ◄─────────────┘
                                                    │
                                                 Snapshot ─► UI / SQLite
```

## Package map

```
skynexius/
  engine/            decision logic - no Qt, no BlueSky, no sockets
    types.py         Observation, Track, OrderEntry, Breakdown, Snapshot
    config.py        AirportSpec (N57, KBTP) + EngineSettings (units in names)
    geo.py           local (north, east) frame maths
    airport.py       runway frame + pattern geometry
    source.py        TrafficSource protocol, SourceMeta
    fusion.py        measured tracks + radio ghosts, association, decay
    classifier.py    ENTRY/DOWNWIND/BASE/FINAL with hysteresis
    models/          physics, rules, fcfs, ml (log-residual over physics)
    order.py         Monte-Carlo ranks, pairwise probabilities, flips
    breakdown.py     spacing/order/runway/report alerts + hysteresis
    advisories.py    fixed templates + forbidden-language guard
    pipeline.py      Engine.update(now, observations) -> Snapshot
    metrics.py       truth derivation and scoring (after a run only)
  sources/           the only place truth exists
    sensor.py        ADS-B coverage/noise/dropout, radio calls
    sim_source.py    PatternSim -> SensorModel -> observations
    trajair.py       generic CSV + raw TrajAir ADS-B adapter, 1 Hz replay, truth
    live_receiver.py readsb/dump978 stub, receive-only, TX impossible
  sim/pattern_sim.py deterministic left-hand pattern traffic
  workers/           QThread stream: source -> engine -> snapshots
    stream_worker.py
  storage/           SQLite: every chart and table reads saved runs only
    schema.py        tables + schema version
    db.py            save_run(), report(), frames(), metrics_for()
    queries.py       every statistics query (the UI imports nothing else)
  ui/                PyQt6 presentation (reads Snapshot only)
    app.py           `python -m skynexius.ui`
    main_window.py   four tabs; permanent RECEIVE ONLY status
    map_widget.py    QPainter map: runway, pattern, tracks, ghosts, ranks
    order_strip.py   predicted landing order with confidence
    alerts.py        severity, banner, WARNING pop-up/sound, ack/snooze
    home_tab.py      staff layout, said-vs-happening, operations counter
    pilot_view.py    own-aircraft view, read-only, simulation banner
    advisory_page.py informational advisory lines, read-only, reply age
    settings_tab.py  edits the saved settings file, never the engine
    stats_tab.py     matplotlib panels over storage.queries only
    testing_tab.py   experiment controls, replay, stored report, exports
    replay.py        play/pause/speed over stored frames
  settings_store.py  saved JSON overrides of EngineSettings (outside engine/)
  train.py           offline GBM training (outside engine/, writes storage)
  adoption.py        offline adoption A/B simulation (labelled "simulation")
  export.py          CSV/PNG export of a stored report
  cli.py             headless run + report + train-ml + adopt
tests/               plain check() scripts + run_all.py
```

Phase 5 added the Pilot View, the Automated Advisory page and the Settings tab
without changing `engine/` - that is the point of the contract. The remaining
phase adds `api/` (FastAPI phone view), which is read-only and binds to
127.0.0.1 by default.

## Why these choices

**Engine separated from everything.** The engine is the part whose correctness
can be argued about, so it must be testable without a UI, a simulator or a
network. `tests/test_engine_purity.py` fails the build if a forbidden import
appears.

**Observations are the only input.** A simulation knows exactly where its
aircraft are; a receiver does not. `SensorModel` is the single boundary where
that advantage is removed, so every downstream number is computed from what a
real station could see. The truth used for scoring is derived from the dataset
*after* the run, in `metrics.py`.

**Ghost tracks.** At a non-towered field a radio call carries a leg name and no
position. Rather than discard that information, it becomes a track with a large,
growing uncertainty. Fusion promotes it to a measured track when ADS-B agrees,
which is exactly what a pilot does - and the uncertainty circle in the map makes
the difference visible.

**Monte-Carlo ordering.** "Number 2" is meaningless unless the gap is larger
than the uncertainty. Sampling ETA distributions gives both a rank probability
and P(A before B), which the breakdown detector needs and a plain sort cannot
provide. It is re-seeded per update so a saved run reproduces exactly.

**Fixed advisory templates.** 47 CFR 87.213(c) forbids directive content and
the project forbids seven phrases. Templates plus a guard test make that a
property of the code, not a habit.

## Phase 1 runtime

`python -m skynexius.cli sim --minutes 12` drives the pattern simulation through
the sensor model and the engine, one simulated second at a time, in-process.
Phase 2 moves the same loop into a `QThread` worker; the engine does not change.

| Concern | Phase 1 | Phase 2 |
|---|---|---|
| UI | CLI | PyQt6 Home tab (map, order, alerts, mismatch, counters) |
| Persistence | in-memory `RunRecord` | still in-memory (SQLite in Phase 3) |
| Simulation | pure-Python PatternSim | same, driven by a QThread worker |
| Live data | stub | stub (receive only) |
| Phone | – | – (Phase 6) |

## Determinism and provenance

Every run carries: `seed`, the full `EngineSettings`, the source name, and a
SHA-256 prefix of the dataset. Nothing is randomised outside seeded generators,
so a report row can always be traced to the exact settings and data that
produced it.

## What the engine can never do

* transmit, key a radio, or open a socket;
* read simulation ground truth or a landing label;
* read a saved result (statistics read SQLite, never the engine);
* invent a number when there is no data: `evaluate_run` returns
  `status='no_truth'` and the UI must show "No data yet - run Model Testing".
