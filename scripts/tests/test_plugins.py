"""Integration test: the SkyNexius plugins inside a detached BlueSky node.

Run from the repository root with:  python scripts/tests/test_plugins.py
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

from scripts.skynnexius import config as cfg  # noqa: E402

ok = True


def check(label, cond, detail=''):
    global ok
    ok = ok and bool(cond)
    print(f'{"PASS" if cond else "FAIL"}  {label} {detail}')


# ------------------------------------------------------------- plugins
loaded = sorted(Plugin.loaded_plugins)
for name in ('SKYNEXIUS_WEATHER', 'SKYNEXIUS_RADIO',
             'SKYNEXIUS_SEQUENCING', 'SKYNEXIUS_ADSB'):
    check(f'plugin {name} loaded', name in loaded, '')
check('apron plugin is gone', 'SKYNEXIUS_APRON' not in loaded,
      f'-> {loaded}')

for command in ('WX', 'CTAF', 'ATIS', 'RADIO', 'UNICOM', 'JOINQ', 'RELEASE',
                'SEQ', 'ALGO', 'MODE', 'ADSB'):
    check(f'command {command} registered', command in Command.cmddict)
for command in ('SPAWN', 'PUSHBACK', 'APPROVE', 'VEHICLE', 'APRON'):
    check(f'command {command} removed', command not in Command.cmddict)

weather = Plugin.loaded_plugins['SKYNEXIUS_WEATHER'].imp.weather_layer
radio = Plugin.loaded_plugins['SKYNEXIUS_RADIO'].imp.radio_layer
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

# ----------------------------------------------------- operating modes
success, message = Command.cmddict['MODE']('STAFF')
check('MODE STAFF accepted', success, f'-> {message}')
check('staff mode disables advisories', cfg.ADVISOR_ENABLED is False)
success, message = Command.cmddict['MODE']('PILOT')
check('MODE PILOT accepted', success, f'-> {message}')
check('pilot mode enables advisories', cfg.ADVISOR_ENABLED is True)
check('pilot mode leaves the automated advisory off',
      cfg.UNICOM_ENABLED is False)
success, message = Command.cmddict['MODE']('ADVISORY')
check('MODE ADVISORY accepted', success, f'-> {message}')
check('advisory mode enables the automated advisory',
      cfg.UNICOM_ENABLED is True)
check('MODE rejects an unknown mode', not Command.cmddict['MODE']('TOWER')[0])
Command.cmddict['MODE']('STAFF')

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

# --------------------------------- pilot model: VFR pattern (RULES)
success, message = Command.cmddict['ALGO']('RULES')
check('ALGO RULES accepted', success, f'-> {message}')
check('algorithm switched to the pilot model', fcfs.algorithm == 'RULES',
      f'-> {type(fcfs.seq).__name__}')
geometry = fcfs.seq.geometry


def spawn_in_pattern(acid, index):
    """Create an aircraft just outside the downwind leg, like a pilot joining."""
    start = (geometry.downwind_start + geometry.left * 1.1
             + geometry.u * (0.5 + 0.35 * index))
    lat, lon = geometry.latlon(start)
    join_lat, join_lon = geometry.latlon(geometry.entry_join)
    heading = math.degrees(math.atan2(
        (join_lon - lon) * math.cos(math.radians(lat)), join_lat - lat)) % 360.0
    bs.traf.cre(acid, 'C172', lat, lon, heading,
                geometry.pattern_alt_ft * 0.3048, 115 * 0.514444)
    bs.stack.stack(f'ALT {acid} {geometry.pattern_alt_ft:.0f}',
                   f'SPD {acid} 115')


spawn_in_pattern('PAT1', 0)
spawn_in_pattern('PAT2', 1)

# At a non-towered field there is no landing clearance to give or withhold
check('pilot model has no landing clearance',
      Command.cmddict['RELEASE']('PAT1')[0] is False,
      f"-> {Command.cmddict['RELEASE']('PAT1')[1]}")
for _ in range(24000):                        # up to 1200 simulated seconds
    bs.sim.step()
    if fcfs.seq.metrics()['landed'] >= 1:
        break

pattern_metrics = fcfs.seq.metrics()
check('pilots landed in the pattern', pattern_metrics['landed'] >= 1,
      f"-> {pattern_metrics['landed']}")
check('no separation violation in the pattern',
      pattern_metrics['violations'] == 0)
check('pattern manoeuvres recorded',
      pattern_metrics['extends'] + pattern_metrics['orbits']
      + pattern_metrics['go_arounds'] >= 1,
      f"-> extends {pattern_metrics['extends']}, orbits "
      f"{pattern_metrics['orbits']}, go-arounds {pattern_metrics['go_arounds']}")
check('pilot rules fired', bool(pattern_metrics['rule_firings']),
      f"-> {pattern_metrics['rule_firings']}")
check('pattern time measured', pattern_metrics['avg_pattern_s'] > 0.0,
      f"-> {pattern_metrics['avg_pattern_s']} s")

print('\nPLUGIN CHECKS', 'PASSED' if ok else 'FAILED')
sys.exit(0 if ok else 1)
