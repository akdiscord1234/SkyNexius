"""Checks for the pure-Python SkyNexius layers (no BlueSky needed).

Run from the repository root with:  python scripts/tests/test_layers.py
"""
import sys
from datetime import datetime, timezone
from pathlib import Path

VERSION_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(VERSION_ROOT.parent))

from scripts.skynnexius import config as cfg
from scripts.skynnexius import unicom
from scripts.skynnexius.fcfs import ArrivalSequencer, wake_category
from scripts.skynnexius.radio import Radio
from scripts.skynnexius.weather import Weather

ok = True


def check(label, cond, detail=''):
    global ok
    ok = ok and bool(cond)
    print(f'{"PASS" if cond else "FAIL"}  {label} {detail}')


# ---------------------------------------------------------------- weather
wx = Weather()
check('airport comes from the settings', wx.airport == 'N57',
      f'-> {wx.airport}')
check('default runway for a westerly wind', wx.runway == '24',
      f'-> {wx.runway}')
check('headwind on 24', abs(wx.headwind('24') - 8.6) < 1.5,
      f'-> {wx.headwind("24"):.1f}')
check('crosswind on 24', abs(wx.crosswind('24') - 8.3) < 1.5,
      f'-> {wx.crosswind("24"):.1f}')

wx.set_wind(46.0, 20.0, 30.0)
check('wind along the runway -> runway 06', wx.runway == '06',
      f'-> {wx.runway}')
check('gust stored', wx.wind_gust == 30.0)
metar = wx.metar(datetime(2026, 11, 22, 12, 50, tzinfo=timezone.utc))
check('metar format', metar.startswith('N57 221250Z 04620G30KT'), f'-> {metar}')

wx.set_visibility(3000.0)
wx.set_ceiling(800.0)
check('IFR category', wx.flight_category() == 'IFR', f'-> {wx.flight_category()}')
wx.set_visibility(300.0)
check('LVP active', wx.lvp_active())
check('LIFR category', wx.flight_category() == 'LIFR')
check('state dict keys', {'metar', 'runway', 'crosswind'} <= set(wx.state()))

# ------------------------------------------------------------------ radio
radio = Radio()
text, channel = radio.phrase('departure', acid='SNX01', rwy='24')
check('departure phrase', text == 'N57 Traffic, SNX01, departing runway 24, N57',
      f'-> {text}')
check('departure on CTAF', channel == 'CTAF')
check('CTAF frequency is the real one', radio.frequencies.get('CTAF') == '123.050',
      f'-> {radio.frequencies.get("CTAF")}')
tx = radio.call('pushback', acid='SNX02', stand='A03')
check('pushback on GND', tx.channel == 'GND', f'-> {tx.line()}')
check('log grows', len(radio.log) == 1)
check('atis letter A', radio.atis_letter() == 'A')

# ------------------------------------------------------------------ unicom
# The automated advisory is informational only, brief, and rate limited.
traffic = [unicom.TrafficItem('N123', 'BE36', 'FINAL', 4.0),
           unicom.TrafficItem('N456', 'C172', 'DOWNWIND', 1.0)]
broadcast = unicom.build_broadcast(traffic, 'N57', '24')
check('broadcast is informational', 'Bonanza' in broadcast.text
      and 'Skyhawk' in broadcast.text, f'-> {broadcast.text[:60]}')
check('broadcast carries no clearance', 'cleared' not in broadcast.text.lower()
      and 'you are' not in broadcast.text.lower())
check('broadcast is short', broadcast.seconds < cfg.UNICOM_MAX_SECONDS,
      f'-> {broadcast.words} words, {broadcast.seconds:.0f} s')
check('broadcast complies', broadcast.ok, f'-> {broadcast.violations}')

service = unicom.AdvisoryService(enabled=True)
first = service.request(0.0, traffic, 'N57', '24')
check('first request answered', first is not None)
check('second request rate limited', service.request(10.0, traffic, 'N57', '24')
      is None)
check('request answered after the interval',
      service.request(cfg.UNICOM_RATE_LIMIT_S + 1.0, traffic, 'N57', '24')
      is not None)
check('directive text is rejected',
      not unicom.check_compliance('You are number two, follow the Bonanza')['ok'])
check('disabled service refuses',
      unicom.AdvisoryService().request(0.0, traffic, 'N57', '24') is None)

# --------------------------------------------------- fcfs (arrivals)
# Arrival separation at 150 kt: M->H 3 nm = 72 s, H->L 6 nm = 144 s,
# M->M 3 nm = 72 s. Slots are never earlier than the aircraft's own ETA.
seq = ArrivalSequencer(runway='27R', now=0.0)
seq.join('A320', eta=100.0, wake='M', now=0.0)
seq.join('B744', eta=180.0, wake='H', now=10.0)
seq.join('C172', eta=250.0, wake='L', now=20.0)
slots = seq.sequence(now=0.0)
check('three arrivals queued', len(slots) == 3)
check('FCFS order kept', [s.acid for s in slots] == ['A320', 'B744', 'C172'])
check('slot respects ETA', abs(slots[0].slot_time - 100.0) < 0.1,
      f'-> {slots[0].slot_time}')
check('medium->heavy separation 72 s', abs(slots[1].slot_time - 180.0) < 0.1,
      f'-> {slots[1].slot_time}')
check('heavy->light separation 144 s', abs(slots[2].slot_time - 324.0) < 0.1,
      f'-> {slots[2].slot_time}')

# A release is refused while the aircraft is not first, or before its slot
early = seq.release('A320', now=50.0)
check('premature release refused', early[0] is False, f'-> {early[1]}')
check('non-first release refused', seq.release('B744', now=100.0)[0] is False)
success, message, released = seq.release('A320', now=100.0)
check('leader released', success, f'-> {message}')

# The released aircraft's wake category must stay in force: B744 may not land
# 45 s after A320, only after the full 72 s separation.
seq.update_eta('B744', 140.0)          # B744 now *wants* to land at 140 s
after = seq.sequence(now=100.0)[0]
check('separation survives release',
      abs(after.slot_time - 172.0) < 0.1, f'-> {after.slot_time}')
check('premature follower release refused',
      seq.release('B744', now=150.0)[0] is False)
check('follower released at its slot', seq.release('B744', now=172.0)[0] is True)

# Landings produce delays measured against the *unimpeded* ETA (the ETA when the
# aircraft joined the queue), and the early/late position against the slot.
seq.record_landing('A320', 100.0)
landing = seq.record_landing('B744', 190.0)      # 10 s later than unimpeded
check('delay measured against unimpeded ETA',
      landing is not None and landing['delay'] == 10.0,
      f"-> {landing and landing['delay']}")
check('unimpeded ETA recorded',
      landing is not None and landing['unimpeded'] == 180.0)
metrics = seq.metrics(fuel_total=1200.0, fuel_holding=300.0)
check('landed counter', metrics['landed'] == 2)
check('average delay', metrics['avg_delay_s'] == 5.0,
      f"-> {metrics['avg_delay_s']}")
check('p95 delay', metrics['p95_delay_s'] == 10.0,
      f"-> {metrics['p95_delay_s']}")
check('fuel reported', metrics['fuel_holding_kg'] == 300.0)
check('no constraint violations', metrics['violations'] == 0)
check('processing time measured', metrics['processing_ms'] >= 0.0)

# A landing that is closer than the required separation is a violation
seq2 = ArrivalSequencer(runway='27R', now=0.0)
seq2.join('H1', eta=0.0, wake='H')
seq2.join('M1', eta=10.0, wake='M')
seq2.sequence(now=0.0)
seq2.release('H1', now=0.0)
seq2.record_landing('H1', 0.0)
# M1 lands only 110 s behind the heavy aircraft (120 s required)
landing = seq2.record_landing('M1', 110.0)
check('separation violation detected', seq2.metrics()['violations'] == 1,
      f"-> {seq2.metrics()['violations']} (required {landing and landing['separation_required']} s)")

print('\nLAYER CHECKS', 'PASSED' if ok else 'FAILED')
sys.exit(0 if ok else 1)
