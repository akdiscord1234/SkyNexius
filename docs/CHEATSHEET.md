# SkyNexius - operator cheat sheet

Quick reference for the simulation, the commands and both user interfaces.

- **Repository root:** `C:/Users/kavet/PycharmProjects/SkyNexius`
- **Working folder:** `scripts/` (BlueSky's work directory *and* the Python package)
- **Python:** `C:\Users\kavet\anaconda3\envs\skynexius\python.exe`

## How to run

| What | Command |
|---|---|
| Everything (BlueSky + layers + portal) | `python scripts/run_skynexius.py` |
| Only the portal, next to a running BlueSky | `python -m scripts.portal` |
| Evaluate FCFS vs RULES headlessly | `python scripts/evaluate.py [--source adsb] [--minutes 20]` |
| Record real ADS-B traffic around the airport | `python scripts/skynnexius/adsb.py record --minutes 3` |
| Inspect a trace (how many real arrivals it carries) | `python scripts/skynnexius/adsb.py inspect --radius 15` |
| Tests (no pytest needed) | `python scripts/tests/test_layers.py`, `test_rules.py`, `test_adsb.py`, `test_plugins.py`, `test_portal.py` |

The airport, the traffic source and the ADS-B trace are set in `scripts/settings.cfg`
(`airport`, `adsb_source`, `adsb_trace`).

BlueSky uses fixed ports (11000/11001), so close any other BlueSky instance
first; the launcher stops with a message if they are taken.

---

# 1. Commands added by this project

All of them work in **either** console: the BlueSky window's command line and the
portal's **Console** tab (they reach the same simulation node).

## Weather layer

| Command | Usage | Effect |
|---|---|---|
| `WX` | `WX` | METAR + runway in use + head/tail/crosswind |
| `WX METAR` | `WX METAR` | Raw METAR string only |
| `WX WIND` | `WX WIND <dir> <spd> [gust]` | Sets wind, re-selects the runway, pushes it into BlueSky's wind field and broadcasts ATIS |
| `WX VIS` | `WX VIS <metres>` | Prevailing visibility (drives VFR/MVFR/IFR/LIFR + LVP) |
| `WX CEIL` | `WX CEIL <feet>` | Cloud ceiling |
| `WX QNH` | `WX QNH <hPa>` | Altimeter setting |
| `WX TEMP` | `WX TEMP <celsius>` | Temperature (dewpoint derived from humidity) |

## Radio layer

| Command | Usage | Effect |
|---|---|---|
| `CTAF` | `CTAF [GND\|TWR\|CTAF\|ATIS] <message>` | Records a transmission (default channel CTAF) |
| `ATIS` | `ATIS` | Broadcasts the current ATIS information |
| `RADIO` | `RADIO` | Channel list, ATIS letter, last five transmissions |

## Apron layer

| Command | Usage | Effect |
|---|---|---|
| `SPAWN` | `SPAWN <stand> [type]` | Creates an aircraft on a stand (A01-A06, B01-B06; A320/B738/E190) and assigns it |
| `PUSHBACK` | `PUSHBACK <acid>` | Queues a pushback request (+ radio call) |
| `APPROVE` | `APPROVE <acid>` | Clears the pushback: 90 s manoeuvre, then taxi clearance |
| `VEHICLE` | `VEHICLE <kind> <stand>` | Sends TUG / FUEL / CATERING / BAGGAGE / BUS to a stand |
| `APRON` | `APRON` | Stands occupied, vehicles active, pushback queue |

## Sequencing layer

| Command | Usage | Effect |
|---|---|---|
| `SEQ` | `SEQ` | Algorithm name, arrival queue (ETA / slot / delay / state) and all run metrics |
| `ALGO` | `ALGO` | Shows the active sequencing algorithm |
| `ALGO` | `ALGO FCFS` or `ALGO RULES` | Switches algorithm. **Resets the run** (queue, landings, fuel, metrics) |
| `PRIORITY` | `PRIORITY <acid>` | Declares an emergency priority and promotes the aircraft (RULES only) |
| `JOINQ` | `JOINQ <acid>` | Puts an aircraft into the arrival queue manually |
| `RELEASE` | `RELEASE <acid>` | Manual landing clearance; refused if the aircraft is not first or its slot has not arrived |

**Automatic, no command needed:** joining the sequence at 35 nm, speed metering,
holding, clearance at the slot, touchdown detection (the aircraft is removed),
go-arounds (RULES), fuel and metric logging.

## ADS-B layer (real traffic)

| Command | Usage | Effect |
|---|---|---|
| `ADSB` | `ADSB` | Which source is active, how many aircraft were seeded, feed errors |
| `ADSB REPLAY` | `ADSB REPLAY data/adsb/n57_trace.csv` | Seed arrivals from a recorded trace (deterministic) |
| `ADSB LIVE` | `ADSB LIVE` | Seed arrivals from the live OpenSky feed (needs internet) |
| `ADSB OFF` | `ADSB OFF` | Stop seeding |

Seeded aircraft are created at the position, altitude, speed and track they had
in the ADS-B data, on a route to the runway, so the sequencer can control them
from there.

---

# 2. BlueSky commands used by this project

The full BlueSky command set (100+ commands with argument types) is in
`bluesky-docs/BLUESKY-COMMAND-TABLE.TXT`; in either console, `HELP <command>`
explains any of them.

## Traffic

| Command | Usage |
|---|---|
| `CRE` | `CRE <acid>,<type>,<lat>,<lon>,<hdg>,<alt ft>,<spd kts>` |
| `DEL` | `DEL <acid>` - remove an aircraft |
| `MOVE` | `MOVE <acid>,<lat>,<lon>,[alt],[hdg],[spd]` |
| `MCRE` | `MCRE <n>,[type],[alt],[spd]` - random traffic in the current view |

## Route / FMS

| Command | Usage |
|---|---|
| `ADDWPT` | `ADDWPT <acid>,<wpname or lat,lon>,[alt],[spd],[afterwp]` |
| `LNAV` | `LNAV <acid>,ON` or `LNAV <acid>,OFF` - follow the route laterally |
| `VNAV` | `VNAV <acid>,ON` or `VNAV <acid>,OFF` - follow altitude/speed constraints |
| `DIRECT` | `DIRECT <acid> <wpname>` |
| `DEST` / `ORIG` | `DEST <acid>,<airport>` / `ORIG <acid>,<airport>` |
| `DELRTE` / `DELWPT` | `DELRTE <acid>` / `DELWPT <acid>,<wpname>` |

## Autopilot

| Command | Usage |
|---|---|
| `ALT` | `ALT <acid>,<feet>,[vertical speed fpm]` |
| `SPD` | `SPD <acid>,<CAS kts or Mach>` |
| `HDG` | `HDG <acid>,<degrees true>` |
| `VS` | `VS <acid>,<feet per minute>` |

## Simulation control

| Command | Usage |
|---|---|
| `OP` / `HOLD` | run / pause |
| `FF` | `FF [HH:MM:SS]` fast-forward, e.g. `FF 0:10:00` |
| `DT` / `DTMULT` | `DT 0.05` timestep, `DTMULT 2` simulation speed |
| `IC` | `IC <scenario>` load a scenario; `IC IC` reload the last one |
| `RESET` | reset the simulation |
| `TAXI` | `TAXI ON` or `TAXI OFF` - global flag that keeps traffic below 1500 ft alive |
| `TIME` / `SEED` | simulated clock / random seed |

## View and information

| Command | Usage |
|---|---|
| `PAN` | `PAN KPHL`, `PAN <acid>`, `PAN LEFT` ... |
| `ZOOM` | `ZOOM 3` (or `+++` / `---`) |
| `SWRAD` | `SWRAD APT 2`, `SWRAD GEO`, `SWRAD GRID` ... |
| `TRAIL` | `TRAIL ON` / `TRAIL <acid> RED` |
| `POS` | `POS <acid>` - position report |
| `ND` / `SSD` | navigation display / state-space diagram for an aircraft |
| `WIND` / `GETWIND` | `WIND <lat>,<lon>,<dir>,<spd>` / `GETWIND <lat>,<lon>,[alt]` |

---

# 3. The PyQt6 portal

Started automatically by the launcher, or with `python -m scripts.portal`.
Status bar: `t=... dt=... x... UTC ... MODE aircraft=... scenario=... [connected]`.

| Tab | What is on it | Commands it sends |
|---|---|---|
| **Traffic** | Live table (Callsign, Lat, Lon, Alt ft, CAS kt, Track, VS fpm); conflicts in red; footer "N aircraft, M in conflict" | - |
| **Weather** | Wind direction/speed/gust, visibility, ceiling, QNH, temperature; **Apply to simulation**, **Restore defaults**; METAR panel with runway, head/crosswind, category, LVP | `WX WIND ...`, `WX VIS ...`, `WX CEIL ...`, `WX QNH ...`, `WX TEMP ...` |
| **Radio** | Channel combo (ATIS 133.400, GND 121.900, TWR 118.500, CTAF 122.800), frequency + ATIS letter, message field, **Transmit**, transcript | `CTAF <channel> <message>` |
| **Apron** | Aircraft / Stand / Type / Vehicle combos; **Spawn**, **Request pushback**, **Clear pushback**, **Dispatch to stand**; stands table, vehicles table, pushback queue | `SPAWN ...`, `PUSHBACK ...`, `APPROVE ...`, `VEHICLE ...` |
| **Algorithm** | **Sequencing algorithm** combo + **Apply (resets the run)**; **Join queue (selected aircraft)**, **Release first**; arrivals table (#, Callsign, Wake, ETA, Slot, Delay, State); summary line `[FCFS] runway 27R ... landed: ...`; **Arrival run metrics** panel | `ALGO FCFS` / `ALGO RULES`, `JOINQ ...`, `RELEASE ...` |
| **Console** | Log of BlueSky `ECHO` output and portal messages; command field + **Send** - accepts every command in this sheet | whatever you type |

**Arrival run metrics panel:** landed, average delay, 95th-percentile delay,
maximum delay, total holding time, holding fuel, sequence changes, separation
violations, landings without clearance, sequencing time (ms). Under RULES the
`SEQ` command also prints go-arounds and promotions.

---

# 4. The BlueSky application

| Area | Feature |
|---|---|
| **Menus** | *File* -> Open scenario (IC), Save IC, Settings; *View*; *Connections*; *Help* (documentation window) |
| **Left panel** | Node/server tree - click a node to make it the active simulation, click a server to add a node. Collapsible with the GUI/Sim toggle |
| **Bottom-left buttons** | `Op` = `OP` (run); `Hold` = `HOLD` (pause); `FF` = fast-forward; `FF10` = `FF 0:0:10`; `IC` = open a scenario; `IC IC` = reload the last scenario |
| **Display toggles** | `SHOWTRAF` (aircraft symbols), `SHOWPZ` (protected zones), `SHOWAPT` (airports), `SHOWWPT` (waypoints), `LABEL` (data labels), `SHOWMAP` (background map) |
| **Radar view** | Drag to pan, scroll to zoom, or use the +/- and arrow buttons; `PAN` / `ZOOM` commands do the same. Click an aircraft to select it (route, `ND <acid>`, `SSD <acid>`) |
| **Console** | Command line at the bottom (`>>`) with the echo/error area above - accepts every BlueSky and every project command |
| **Status bar** | `t`, `dt`, `Speed`, `UTC`, `Mode` (Init/Hold/Operate), `Aircraft`, `Conflicts cur/total`, `LoS cur/total` |

---

# 5. "I want to..." - where to go

| Goal | Where |
|---|---|
| Switch FCFS to rule-based (or back) | Portal -> **Algorithm** tab -> *Sequencing algorithm* + **Apply**, or `ALGO RULES` / `ALGO FCFS` |
| Create one arrival by hand | BlueSky console: `CRE KLM1,A320,40.1,-74.6,230,11000,250`, then `ADDWPT`, `LNAV ON` |
| Change the whole arrival stream | edit `scripts/scenario_builder.py` (`FLIGHTS` table) and restart |
| Test the emergency priority | `PRIORITY SNX03` (RULES only) |
| See a clearance being refused | **Algorithm** tab -> **Release first** before the slot |
| Read the run metrics | **Algorithm** tab panel, or `SEQ` |
| Change wind / visibility | **Weather** tab, or `WX WIND 200 25` |
| Talk on the frequency | **Radio** tab -> type -> **Transmit** |
| Ground handling demo | **Apron** tab -> **Spawn** -> **Request pushback** -> **Clear pushback** |
| Watch a whole run quickly | BlueSky console: `FF 0:12:00` |

---

# 6. Testing the rules algorithm

The rule-based algorithm emulates pilots at a **non-towered** field: nobody
assigns a sequence, each aircraft decides with IF-THEN rules (hold, slow down,
go around, yield to the aircraft ahead, declared priority) from what it can see.

1. Set the airport and the traffic source in `scripts/settings.cfg`
   (`airport = 'N57'`, `adsb_source = 'sim'` or `'adsb'`).
2. Start the simulation (`python scripts/run_skynexius.py`), then in the portal's
   **Algorithm** tab choose `RULES` and press **Apply** (or type `ALGO RULES`).
3. Watch the arrivals table (ETA / slot / delay / state per aircraft) and the
   **Arrival run metrics** panel.
4. Read what the rules decided: `SEQ` prints the run summary, and `ADSB` reports
   the traffic source. The published state also carries the last audit entries
   (which rule fired for which aircraft, and why).
5. Compare against the baseline: the same demand with `ALGO FCFS`, or headless
   with `python scripts/evaluate.py`, which runs both and prints one table.

What to look for:

- `sequence_changes` should be 0 for FCFS, and only non-zero under RULES when a
  promotion or a go-around really changed the landing order;
- `violations` and `uncleared` should stay at 0; if they are not, the spacing
  rules or the control loop are wrong (not the demand);
- `go_arounds` shows how often speed control could no longer save the spacing;
- the rule-firing counts show which rules actually drive the run; a rule that
  never fires is dead weight.

Headless evaluation (identical demand for both algorithms, no GUI):

    python scripts/evaluate.py --minutes 20                 # generated scenario
    python scripts/evaluate.py --source adsb --minutes 20   # real ADS-B trace

For real traffic, record a trace first (`adsb.py record --minutes 3`) or leave
`adsb_trace` empty and set `adsb_source = 'adsb'` to use the live feed.

---

# 7. Good to know

- `ALGO` **resets the run** (queue, landings, fuel, metrics). That is deliberate:
  FCFS and RULES runs are measured separately.
- Aircraft **disappear at the runway threshold**: a landing is detected there and
  the airframe is removed, as if it had vacated the runway.
- Separation is distance-based and converted to time with a 150 kt approach
  speed (`ARRIVAL_SEPARATION_NM` in `scripts/skynnexius/fcfs.py`). Treat those
  numbers as explicit assumptions to validate, not as operational values.
- Delays are measured against the ETA the aircraft had when it *entered* the
  sequencing area (unimpeded reference); `assigned` is the delay the sequencer
  imposed. Both appear in the landing records.
- The apron layer is independent of the sequencing layer in this version: a
  pushback produces a taxi clearance and a radio call, nothing else.
- Radio frequencies and the stand layout are demo values for KPHL.
- The default airport is **N57 New Garden Airport** (Toughkenamon PA), a real
  non-towered field: one runway 06/24, CTAF 123.05, thresholds and headings taken
  from the FAA data. Change it with `airport` in `settings.cfg`; the code only
  needs the airport in `scripts/skynnexius/config.py` (`AIRPORT_DB`) or in the
  BlueSky navigation database.
- ADS-B aircraft are re-created on *our* approach route: their real position,
  altitude, speed and track are used as the initial condition, but the flight
  after that is simulated, which is what lets the sequencer control them.
- BlueSky's bundled performance data has no light GA aircraft, so pattern
  traffic uses the available jets at pattern speeds.




