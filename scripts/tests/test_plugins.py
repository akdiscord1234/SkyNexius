"""Integration test: the SkyNexius plugins inside a detached BlueSky node.

Run from the repository root with:  python scripts/FCFS/tests/test_plugins.py
"""
import math
import sys
from pathlib import Path

VERSION_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(VERSION_ROOT.parent))

import numpy as np

import bluesky as bs

# The plugins and settings.cfg of this version live in VERSION_ROOT
bs.init(mode='sim', detached=True, workdir=str(VERSION_ROOT))

from bluesky.core.plugin import Plugin       # noqa: E402
from bluesky.stack.cmdparser import Command  # noqa: E402

ok = True


def check(label, cond, detail=''):
    global ok
    ok = ok and bool(cond)
    print(f'{"PASS" if cond else "FAIL"}  {label} {detail}')


# ------------------------------------------------------------- plugins
loaded = sorted(Plugin.loaded_plugins)
for name in ('SKYNEXIUS_WEATHER', 'SKYNEXIUS_RADIO',
             'SKYNEXIUS_APRON', 'SKYNEXIUS_SEQUENCING'):
    check(f'plugin {name} loaded', name in loaded, '')

for command in ('WX', 'CTAF', 'ATIS', 'RADIO', 'SPAWN', 'PUSHBACK', 'APPROVE',
                'VEHICLE', 'APRON', 'JOINQ', 'RELEASE', 'SEQ'):
    check(f'command {command} registered', command in Command.cmddict)

weather = Plugin.loaded_plugins['SKYNEXIUS_WEATHER'].imp.weather_layer
radio = Plugin.loaded_plugins['SKYNEXIUS_RADIO'].imp.radio_layer
apron = Plugin.loaded_plugins['SKYNEXIUS_APRON'].imp.apron_layer
fcfs = Plugin.loaded_plugins['SKYNEXIUS_SEQUENCING'].imp.sequencing_layer

# ------------------------------------------------------------- weather
success, message = Command.cmddict['WX']('WIND 200 25 35')
check('WX WIND accepted', success, f'-> {message}')
check('weather model updated',
      (weather.wx.wind_dir, weather.wx.wind_speed, weather.wx.wind_gust)
      == (200.0, 25.0, 35.0))
check('runway follows wind', weather.wx.runway == '24',
      f'-> {weather.wx.runway}')

wind = bs.traf.wind
wind_ms = float(np.hypot(wind.vnorth[0, 0], wind.veast[0, 0]))
check('wind pushed into BlueSky', abs(wind_ms - 25 * 0.514444) < 1.0,
      f'-> {wind_ms:.2f} m/s (25 kt)')
check('WX bad input rejected', not Command.cmddict['WX']('WIND abc')[0])

# --------------------------------------------------------------- radio
success, message = Command.cmddict['CTAF']('SkyNexius portal checking in')
check('CTAF accepted', success, f'-> {message}')
check('transmission logged', len(radio.radio.log) >= 2)
check('ATIS broadcasts', Command.cmddict['ATIS']('')[0])
check('channel routing', 'GND' in Command.cmddict['CTAF']('GND test')[1])

# --------------------------------------------------------------- apron
success, message = Command.cmddict['SPAWN']('A01')
check('SPAWN accepted', success, f'-> {message}')
check('aircraft created', 'SKY01' in bs.traf.id, f'-> {list(bs.traf.id)}')
check('stand occupied', apron.apron.stands['A01'].occupant == 'SKY01')
check('no NaN in traffic state',
      not any(math.isnan(value) for value in
              (bs.traf.tas[0], bs.traf.cas[0], bs.traf.alt[0])))

check('PUSHBACK accepted', Command.cmddict['PUSHBACK']('SKY01')[0])
check('pushback queued', apron.apron.pushback_queue() == ['SKY01'])
check('vehicle dispatch', Command.cmddict['VEHICLE']('FUEL A01')[0])
check('APPROVE accepted', Command.cmddict['APPROVE']('SKY01')[0])
check('pushback running', 'SKY01' in apron.apron.pushing)

# Run 120 simulated seconds: the pushback completes and a taxi call follows
for _ in range(2402):
    bs.sim.step()
check('pushback completed', not apron.apron.pushing)
check('stand vacated', apron.apron.stands['A01'].occupant == '')
check('taxi call transmitted', any(tx.kind == 'taxi' for tx in radio.radio.log))
check('simulation running', bs.sim.state == bs.OP and bs.sim.simt > 100,
      f'-> t={bs.sim.simt:.1f}s')

# ------------------------------------------- fcfs arrival sequencing
# A new inbound aircraft 20 nm from the runway threshold
import math                                          # noqa: E402

thr_lat, thr_lon = fcfs.thr_lat, fcfs.thr_lon
distance_nm, bearing = 20.0, 75.0
delta = distance_nm / 60.0
inbound_lat = thr_lat + delta * math.cos(math.radians(bearing))
inbound_lon = thr_lon + (delta * math.sin(math.radians(bearing)) /
                         math.cos(math.radians(thr_lat)))
inbound_hdg = math.degrees(math.atan2(
    (thr_lon - inbound_lon) * math.cos(math.radians(thr_lat)),
    thr_lat - inbound_lat)) % 360.0

bs.traf.cre('ARR1', 'A320', inbound_lat, inbound_lon, inbound_hdg,
            6000 * 0.3048, 240 * 0.514444)
bs.stack.stack(f'ADDWPT ARR1,{thr_lat:.5f},{thr_lon:.5f}',
               'LNAV ARR1,ON', 'ALT ARR1 6000', 'SPD ARR1 240')
for _ in range(100):                    # 5 simulated seconds
    bs.sim.step()

check('arrival joined the queue', fcfs.seq.position('ARR1') == 1,
      f'-> {fcfs.seq.position("ARR1")}')

# A release before the slot must be refused
success, message = Command.cmddict['RELEASE']('ARR1')
check('premature release refused', not success, f'-> {message}')

# Fly the approach until the aircraft lands
landed = False
for _ in range(24000):                       # up to 1200 simulated seconds
    bs.sim.step()
    if fcfs.seq.metrics()['landed'] >= 1:
        landed = True
        break

check('aircraft landed', landed)
for _ in range(20):                     # let the DEL of the landing be processed
    bs.sim.step()
check('aircraft removed after landing', 'ARR1' not in bs.traf.id)
metrics = fcfs.seq.metrics(fcfs.fuel_total, fcfs.fuel_holding)
check('delay measured', metrics['avg_delay_s'] > 0,
      f"-> {metrics['avg_delay_s']} s")
check('holding fuel accounted', metrics['fuel_holding_kg'] >= 0.0)
check('no separation violation', metrics['violations'] == 0)
check('processing time measured', metrics['processing_ms'] > 0.0,
      f"-> {metrics['processing_ms']} ms")
check('clearance call transmitted',
      any(tx.kind in ('clearance', 'landing') for tx in radio.radio.log))

# --------------------------------------- rule-based sequencing (RULES)
success, message = Command.cmddict['ALGO']('RULES')
check('ALGO RULES accepted', success, f'-> {message}')
check('algorithm switched to RULES', fcfs.algorithm == 'RULES')


def spawn_inbound(acid, distance_nm, bearing, height_ft, speed_kt):
    """Create an aircraft on a straight-in approach to the threshold."""
    delta = distance_nm / 60.0
    lat = thr_lat + delta * math.cos(math.radians(bearing))
    lon = thr_lon + (delta * math.sin(math.radians(bearing))
                     / math.cos(math.radians(thr_lat)))
    hdg = math.degrees(math.atan2(
        (thr_lon - lon) * math.cos(math.radians(thr_lat)),
        thr_lat - lat)) % 360.0
    bs.traf.cre(acid, 'A320', lat, lon, hdg, height_ft * 0.3048,
                speed_kt * 0.514444)
    bs.stack.stack(f'ADDWPT {acid},{thr_lat:.5f},{thr_lon:.5f}',
                   f'LNAV {acid},ON', f'ALT {acid} {height_ft:.0f}',
                   f'SPD {acid} {speed_kt:.0f}')


spawn_inbound('RUL1', 18.0, 70.0, 6000.0, 240.0)
spawn_inbound('RUL2', 24.0, 85.0, 7000.0, 240.0)
for _ in range(200):                    # 10 simulated seconds
    bs.sim.step()

check('both aircraft joined the rule sequence',
      fcfs.seq.position('RUL1') > 0 and fcfs.seq.position('RUL2') > 0,
      f"-> {fcfs.seq.position('RUL1')}, {fcfs.seq.position('RUL2')}")
check('the rule engine produced decisions',
      {'RUL1', 'RUL2'} <= set(getattr(fcfs.seq, 'decisions', {})),
      f"-> {sorted(getattr(fcfs.seq, 'decisions', {}))}")

# Declared priority promotes the second aircraft (14 CFR 91.113(c))
check('PRIORITY accepted', Command.cmddict['PRIORITY']('RUL2')[0])
for _ in range(100):
    bs.sim.step()
check('priority aircraft promoted', fcfs.seq.position('RUL2') == 1,
      f"-> position {fcfs.seq.position('RUL2')}")
check('promotion audited',
      any(item['rule'] == 'declare_priority' for item in fcfs.seq.audit))

for _ in range(24000):                  # up to 1200 simulated seconds
    bs.sim.step()
    if fcfs.seq.metrics()['landed'] >= 2:
        break
rule_metrics = fcfs.seq.metrics()
check('rules landed both aircraft', rule_metrics['landed'] == 2,
      f"-> {rule_metrics['landed']}")
check('rule metrics reported',
      rule_metrics['algorithm'] == 'RULES' and 'rule_firings' in rule_metrics)
check('rule firings recorded', bool(rule_metrics['rule_firings']),
      f"-> {rule_metrics['rule_firings']}")
check('no separation violation under rules', rule_metrics['violations'] == 0)
check('sequencing time measured', rule_metrics['processing_ms'] > 0.0)

print('\nPLUGIN CHECKS', 'PASSED' if ok else 'FAILED')
sys.exit(0 if ok else 1)
