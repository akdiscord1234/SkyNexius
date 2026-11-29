# TrajAir data goes here

**No dataset is bundled with this repository.** SkyNexius must never show a
number that a run did not produce, so the replay loader is tested against a
synthetic TrajAir-shaped CSV and the project's own recorded traces until a real
day file is placed in this folder.

## How to add a day

1. Download TrajAir (Patrizi et al., *Predicting Like A Pilot*, 2022) from
   Figshare, article **14866251** (`7days1.zip`, ~37 MB).
2. Unzip it here so the day files land in
   `data/trajair/7days1/raw_data/<date>_adsb/<n>.csv`.
3. Run the replay against a raw day file, naming the airport it was recorded at:

```
C:\Users\kavet\anaconda3\envs\skynexius\python.exe -m skynexius.cli replay ^
    --file data/trajair/7days1/raw_data/09-18-20_adsb/1.csv ^
    --airport KBTP --save
```

`--airport` matters: TrajAir was recorded at **KBTP** Pittsburgh/Butler
Regional, not at the N57 default. Without it the runway geometry belongs to a
different field and nothing classifies correctly.

Useful replay flags: `--start-s` / `--duration-s` clip the day to a window
(times are rebased to 0 for the clip), `--seed` changes the fusion seed, and
`--save` writes the run to the SQLite database so the Statistics tab can chart
it.

## The two file layouts

The loader recognises both published layouts automatically.

### Raw ADS-B day files (`raw_data/`)

Header: `Date,Time,Lat,Lon,Altitude,Speed,Heading,Tail,...`. The adapter
(`skynexius/sources/trajair.py`) converts a raw row into a `Sample`:

| Raw column | Becomes | Rule |
|---|---|---|
| `Tail` | `callsign` | trailing whitespace stripped |
| `Date` + `Time` | `time_s` | parsed, then rebased to seconds from the first row |
| `Altitude` | `alt_ft` | **AGL**, so field elevation is added to reach MSL |
| `Speed` | `gs_kt` | as published |
| `Heading` | `trk_deg` | as published |
| `Lat`/`Lon` | `lat_deg`/`lon_deg` | as published |

`on_ground` is not a published column. It is inferred from behaviour: a contact
inside 1.0 nm of the active threshold, below 55 kt, and not climbing faster than
200 ft/min is read as being on the ground, and is released back to "airborne"
above 75 kt or 1500 ft AGL. Without that inference the feed's frozen altitude
means no touchdown is ever detected.

### Processed trajectory files (`processed_data/`)

Space-separated tracks in local Cartesian kilometres with the origin at the
runway end, one file per aircraft. These are useful for trajectory prediction but
carry no timestamps, so they cannot be replayed for order accuracy.

## Required columns

The generic loader accepts common aliases; a file missing any of these is
rejected with an explicit error (it never invents a value):

| Field | Accepted names |
|---|---|
| time | `time`, `time_s`, `timestamp`, `Time`, `epoch`, `seconds` |
| callsign | `callsign`, `Callsign`, `icao24`, `aircraft` |
| latitude | `lat`, `latitude`, `Latitude`, `Lat`, `lat_deg` |
| longitude | `lon`, `longitude`, `Longitude`, `Lon`, `lng` |

Optional: `alt_ft`/`altitude`, `gs_kt`/`groundspeed`, `trk_deg`/`track`,
`on_ground`.

## What the run reports

* `status: no_truth` when fewer than two aircraft are observed landing - the
  honest answer for a day with no pattern traffic;
* otherwise landing-order accuracy, Kendall's tau, breakdown precision/recall,
  warning lead time, false alerts per hour and order flips per minute, each with
  the seed and dataset hash of the run that produced it.

Ground truth (observed landing times) is derived **after** the run, in
`skynexius/engine/metrics.py`; the engine never sees it.

## Measured result for `09-18-20_adsb/1.csv`

Recorded 2020-09-18, 19.48 h of feed, 76 013 usable samples, 218 callsigns.
Replayed at KBTP with `--save`:

| Metric | Value |
|---|---|
| `status` | `ok` |
| frames / evaluated updates | 70 142 / 6 787 |
| landing-order accuracy (complete order) | 0.000 |
| landing-order accuracy (known aircraft) | 0.387 |
| Kendall's tau | 0.122 |
| order flips per minute | 0.070 |
| false alerts per hour | 6.36 |
| non-pair alerts per hour | 13.91 |
| landings inferred | 60 |

Two things to read carefully:

* **60 landings vs 19 aircraft.** Ground truth counts one landing per aircraft;
  the engine counts one per touchdown. Eleven aircraft in this day flew repeated
  circuits (N40925 13 episodes, N13337 15), so 60 is the honest count of
  touchdowns, not an over-count. See `docs/PHASES.md`.
* **No warning lead time is reported.** The metric is only computed when an
  alert coincides with a real order inversion. This day had 0.070 flips/min, so
  no alert landed on a genuine pair and the metric is absent rather than zero.
  The same reason makes breakdown precision/recall 0.000: a quiet field offers
  no breakdown to detect.

The full breakdown, including why breakdown precision is 0.0, is in
`docs/PHASES.md` under "Engine v0.2.1 - first real TrajAir replay".
