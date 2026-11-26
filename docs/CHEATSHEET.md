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
| Evaluate conditions A / B headlessly | `python scripts/evaluate.py [--source adsb] [--minutes 20] [--conditions ABC]` |
| Evaluate against a TrajAir trajectory file | `python scripts/trajair_eval.py --file data/trajair/trajair_day.csv` |
| Record real ADS-B traffic around the airport | `python scripts/skynnexius/adsb.py record --minutes 3` |
| Inspect a trace (how many real arrivals it carries) | `python scripts/skynnexius/adsb.py inspect --radius 15` |
| Tests (no pytest needed) | `python scripts/tests/test_layers.py`, `test_adsb.py`, `test_information.py`, `test_pattern.py`, `test_trajair.py`, `test_plugins.py`, `test_portal.py` |

The airport, the traffic source and the ADS-B trace are set in `scripts/settings.cfg`
(`airport`, `adsb_source`, `adsb_trace`).

The **TrajAir** evaluation is deliberately *not* part of the portal window: it
runs offline against a recorded trajectory file, so it is a separate command
(`scripts/trajair_eval.py`, see section 7).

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
| `UNICOM` | `UNICOM` | Automated advisory state: on/off, replies, refusals, last broadcast + compliance |
| `UNICOM` | `UNICOM ON` / `UNICOM OFF` | Enable or disable the automated advisory |
| `UNICOM` | `UNICOM REQUEST` | One request, one brief informational reply on the CTAF (rate limited to 60 s) |

The automated advisory is not a conversational agent. One deliberate request
produces one short, *informational* broadcast (47 CFR 87.219 caps it at one
minute; 87.213(c) forbids anything directive such as "cleared" or "you are
number two"). It is rate limited to one reply per 60 s. The trigger is two mic
clicks in the portal, or `UNICOM REQUEST`; ordinary calls such as "traffic
advisory" cannot set it off.

## Sequencing layer

| Command | Usage | Effect |
|---|---|---|
| `SEQ` | `SEQ` | Algorithm name, arrival queue (ETA / slot / delay / state) and all run metrics |
| `ALGO` | `ALGO` | Shows the active sequencing algorithm |
| `ALGO` | `ALGO FCFS` or `ALGO RULES` | Switches algorithm. **Resets the run** (queue, landings, fuel, metrics) |
| `MODE` | `MODE` | Current operating mode, advisories on/off, automated UNICOM on/off |
| `MODE` | `MODE STAFF` \| `MODE PILOT` \| `MODE ADVISORY` | Selects the operating mode and drives the simulation with it |
| `ADVISE` | `ADVISE` / `ADVISE ON` / `ADVISE OFF` | SkyNexius advisories on or off (RULES only) |
| `INFO` | `INFO` / `INFO RADIO\|ADSB\|VISUAL ON\|OFF` | The pilots' information sources (RULES only) |
| `PRIORITY` | `PRIORITY <acid>` | Declares an emergency priority (RULES only; the pilot model refuses it — right of way follows 91.113) |
| `JOINQ` | `JOINQ <acid>` | Puts an aircraft into the arrival queue manually |
| `RELEASE` | `RELEASE <acid>` | Manual landing clearance; refused at a non-towered field and if the slot has not arrived |

### Operating modes

`MODE` selects one of the three roles of the project, and drives the layers to
match:

| Mode | Advisories | Automated UNICOM | Who it is for |
|---|---|---|---|
| `STAFF` | off | off | Airport staff: a tower's *awareness* without any authority |
| `PILOT` | on | off | Pilots receive the SkyNexius advisories as they fly |
| `ADVISORY` | on | on | Pilots plus the automated advisory on the CTAF |

The default is `STAFF`; the portal's **Modes** tab switches it with the same
command.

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
Status bar: `t=... dt=... x... UTC ... MODE aircraft=... scenario=... [connected]`
on the left, and the current operating mode (`mode STAFF`) on the right.

| Tab | What is on it | Commands it sends |
|---|---|---|
| **Traffic** | Live table (Callsign, Lat, Lon, Alt ft, CAS kt, Track, VS fpm); conflicts in red; footer "N aircraft, M in conflict" | - |
| **Weather** | Wind direction/speed/gust, visibility, ceiling, QNH, temperature; **Apply to simulation**, **Restore defaults**; METAR panel with runway, head/crosswind, category, LVP | `WX WIND ...`, `WX VIS ...`, `WX CEIL ...`, `WX QNH ...`, `WX TEMP ...` |
| **Radio** | Channel combo (the active airport's channels: N57 has only CTAF 123.050; KPHL adds ATIS 133.400, GND 121.900, TWR 118.500, CTAF 122.800), frequency + ATIS letter, message field, **Transmit**, transcript, automated-advisory status line | `CTAF <channel> <message>`; typing `advisory` sends `UNICOM REQUEST` |
| **Algorithm** | Aircraft combo (for Join queue / Release), **Sequencing algorithm** combo + **Apply (resets the run)**; **Join queue (selected aircraft)**, **Release first**; arrivals table (#, Callsign, Wake, ETA, Slot, Delay, State); summary line `[FCFS] runway 27R ... landed: ...`; **Arrival run metrics** panel | `ALGO FCFS` / `ALGO RULES`, `JOINQ ...`, `RELEASE ...` |
| **Console** | Log of BlueSky `ECHO` output and portal messages; command field + **Send** - accepts every command in this sheet | whatever you type |
| **Data** | Traffic source combo (Simulated scenario / Recorded ADS-B trace / Live ADS-B), recorded-trace browser (file, rows, aircraft, duration, size) with **Refresh list** and a preview of the selected trace; **Use selected trace**, **Start live ADS-B**, **Return to simulation**; ADS-B status line | `ADSB REPLAY <path>`, `ADSB LIVE`, `ADSB OFF` |
| **Modes** | Operating-mode combo (Airport staff / Pilot / Automated advisory) + **Mute advisory audio** checkbox; three role pages in a stack (see below) | `MODE STAFF` / `MODE PILOT` / `MODE ADVISORY`, `UNICOM REQUEST` |

The **Modes** tab has one page per role:

- **Airport staff** - read-only awareness: predicted landing order (#, callsign,
  type, leg, distance, predicted #, gap), order-breakdown warnings with reasons,
  and the radio-only "ghost" tracks (heard on the radio, not seen on ADS-B).
  A banner states that nothing here clears an aircraft to land.
- **Pilot** - own-ship selector; the advisory card (*"you are predicted #2
  behind ..."*) plus the reason line (*"SR22 straight-in, 25 kt faster, predicted
  gap 15 s"*); the nearby traffic in that pilot's own belief with its source
  (RADIO / ADSB / VISUAL) and age.
- **Automated advisory** - **Mic clicks (2) - request advisory** (the deliberate
  trigger), the last broadcast, its compliance badge (words, seconds, violations),
  and the request log. The scope note cites 87.219, 87.213(c) and AC 90-66.

Advisory audio is spoken through Qt's text-to-speech engine, so no extra
dependency is needed; the **Mute advisory audio** checkbox silences it while the
advisories keep flowing. The Modes tab shows `speech on`, `speech muted`, or
`speech unavailable (...)` when the platform has no engine.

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
| Test the emergency priority | `PRIORITY SNX03` (RULES only; the pilot model refuses it) |
| See a clearance being refused | **Algorithm** tab -> **Release first** before the slot |
| Read the run metrics | **Algorithm** tab panel, or `SEQ` |
| Change wind / visibility | **Weather** tab, or `WX WIND 200 25` |
| Talk on the frequency | **Radio** tab -> type -> **Transmit** |
| Switch role (staff / pilot / advisory) | **Modes** tab -> *Operating mode*, or `MODE PILOT` |
| Hear the advisory spoken | **Modes** tab -> *Pilot* page (speech on); untick **Mute advisory audio** to silence |
| Ask for one automated advisory | **Modes** tab -> *Automated advisory* -> **Mic clicks (2)**, or `UNICOM REQUEST` |
| Feed real ADS-B traffic | **Data** tab -> choose a trace -> **Use selected trace**, or `ADSB REPLAY data/adsb/n57_trace.csv` |
| See which traces are available | **Data** tab trace browser, or `ADSB` for the active source |
| Watch a whole run quickly | BlueSky console: `FF 0:12:00` |

---

# 6. Testing the rules algorithm

The rule-based algorithm emulates pilots at a **non-towered** field: nobody
assigns a sequence, each aircraft decides with IF-THEN rules (hold, slow down,
go around, yield to the aircraft ahead) from what it can see. There is no
clearance authority and no priority mechanism to declare: right of way follows
14 CFR 91.113.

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
   with `python scripts/evaluate.py`, which runs conditions A and B by default
   and prints one table. Add `--conditions ABC` for the idealised tower.

What to look for:

- `sequence_changes` should be 0 for FCFS, and only non-zero under RULES when a
  promotion or a go-around really changed the landing order;
- `violations` and `uncleared` should stay at 0; if they are not, the spacing
  rules or the control loop are wrong (not the demand);
- `go_arounds` shows how often speed control could no longer save the spacing;
- the rule-firing counts show which rules actually drive the run; a rule that
  never fires is dead weight.

Headless evaluation (identical demand for each condition, no GUI):

    python scripts/evaluate.py --minutes 20                 # generated scenario
    python scripts/evaluate.py --source adsb --minutes 20   # real ADS-B trace

The three conditions are:

| Condition | What it is | How to reproduce |
|---|---|---|
| **A** | Baseline: pilots sequence themselves from limited information | `MODE STAFF` / `ADVISE OFF` |
| **B** | SkyNexius: pilots get the advisories | `MODE PILOT` / `ADVISE ON` |
| **C** | Idealised central tower (the comparison, not an option for pilots) | `ALGO FCFS` with `RELEASE` |

For real traffic, record a trace first (`adsb.py record --minutes 3`) or leave
`adsb_trace` empty and set `adsb_source = 'adsb'` to use the live feed.

---

# 7. TrajAir evaluation (separate menu)

The TrajAir evaluation is a separate, offline command - deliberately *not* a tab
in the portal, because it runs against a recorded trajectory file rather than a
live simulation.

    python scripts/trajair_eval.py --file data/trajair/trajair_day.csv
    python scripts/trajair_eval.py --file data/adsb/n57_trace.csv --by-point

No dataset is bundled with the repository. Download TrajAir from the link in
Patrizi et al., *Predicting Like A Pilot* (2022) and point `--file` at one day's
CSV; the project's own ADS-B traces also work as a smoke test.

The dataset carries trajectories, not landing-order decisions, so the order is
derived from the trajectories and the five metrics are computed against the
SkyNexius predictor (ETA = distance / speed):

| Metric | Meaning |
|---|---|
| landing-order accuracy | fraction of predicted orders that match the observed order |
| Kendall's tau | rank correlation between predicted and observed order |
| warning lead time | seconds of advance warning before the predicted gap closes |
| order-swap precision / recall | how well the predicted order swaps match the real ones |
| false alerts per hour | unnecessary advisories per simulated hour |

`--by-point` evaluates the whole file as one group; the default splits by whole
day, so no flight leaks across the split. That split is the one to use for
reporting: random point splits inflate the numbers.

---

# 8. Good to know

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
- The apron layer has been removed from the project; there is no ground handling
  in the portal or the simulation.
- Radio frequencies are demo values (KPHL's) except the active airport's own
  CTAF, which comes from `AIRPORT_DB` in `scripts/skynnexius/config.py`.
- The automated advisory is informational only. It never clears, sequences or
  instructs an aircraft; the pilot in command decides. It is also rate limited to
  one broadcast per 60 s, and each broadcast is capped at 60 s / 100 words.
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




