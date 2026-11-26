"""Checks for the VFR pattern pilot model (geometry, rules, sequencer).

Run from the repository root with:  python scripts/tests/test_pattern.py
"""
import sys
from pathlib import Path

VERSION_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(VERSION_ROOT.parent))

from scripts.skynnexius.pattern import (  # noqa: E402
    BASE, DOWNWIND, ENTRY, EXTEND, FINAL, GO_AROUND, ORBIT, Pilot,
    PatternContext, PatternGeometry, PatternParameters, PatternSequencer,
    TURN_BASE)
from scripts.skynnexius.ruleengine import RuleEngine                 # noqa: E402
from scripts.skynnexius.pattern import default_rules            # noqa: E402

ok = True


def check(label, cond, detail=''):
    global ok
    ok = ok and bool(cond)
    print(f'{"PASS" if cond else "FAIL"}  {label} {detail}')


# ------------------------------------------------------------- geometry
# N57 runway 24: threshold at the airport, landing direction 226 degrees
geometry = PatternGeometry((39.834051, -75.765046), 226.0, elevation_ft=435.2)
check('pattern altitude is field + 1000 ft',
      abs(geometry.pattern_alt_ft - 1435.2) < 0.1, f'-> {geometry.pattern_alt_ft}')
check('downwind start is beyond the departure end',
      geometry.downwind_start.dot(geometry.u) > geometry.abeam.dot(geometry.u))
check('abeam point is offset to the left of the landing direction',
      geometry.abeam.dot(geometry.left) > 0.0)
check('final fix is before the threshold',
      geometry.final_fix.dot(geometry.u) < 0.0)
check('leg of the downwind line is DOWNWIND',
      geometry.leg(geometry.abeam) == DOWNWIND)
check('leg of the final approach is FINAL',
      geometry.leg(geometry.final_fix * 0.5) == FINAL)
check('leg far upwind is ENTRY',
      geometry.leg(geometry.downwind_start + geometry.u * 2.0) == ENTRY)
check('base turn point is on the BASE leg',
      geometry.leg((geometry.abeam + geometry.final_fix) * 0.5) == BASE)
lat, lon = geometry.latlon(geometry.threshold)
check('threshold position round trip',
      abs(lat - 39.834051) < 1e-6 and abs(lon + 75.765046) < 1e-6)
check('glide altitude below the pattern altitude on final',
      geometry.glide_altitude(geometry.final_fix * 0.3) < geometry.pattern_alt_ft)

# --------------------------------------------------------------- rules
engine = RuleEngine(default_rules())
params = PatternParameters()


def context(leg, distance, time_to_threshold, busy_in, gap=None, now=0.0):
    return PatternContext(now=now, own=Pilot(acid='T1', leg=leg),
                          distance_nm=distance,
                          time_to_threshold=time_to_threshold,
                          runway_busy_until=now + busy_in,
                          ahead_gap_s=gap, runway_clear=busy_in <= 0.0,
                          params=params)


def path_rule(ctx):
    decisions = engine.evaluate(ctx, ('PATH',))
    return decisions[0] if decisions else None


check('downwind with a busy runway -> extend',
      path_rule(context(DOWNWIND, 2.0, 90.0, busy_in=150.0)).action == EXTEND)
check('downwind with a much later slot -> orbit',
      path_rule(context(DOWNWIND, 2.0, 60.0, busy_in=300.0)).action == ORBIT)
check('downwind with a free runway -> turn base',
      path_rule(context(DOWNWIND, 2.0, 90.0, busy_in=0.0)).rule == 'turn_base')
check('final with the runway free -> continue',
      path_rule(context(FINAL, 0.5, 20.0, busy_in=0.0)).rule == 'continue_final')
check('short final into an occupied runway -> go around',
      path_rule(context(FINAL, 0.4, 12.0, busy_in=30.0)).action == GO_AROUND)

# ------------------------------------------------------------ sequencer
sequencer = PatternSequencer(geometry=geometry, runway='24')
sequencer.join('AC1', eta=100.0, wake='L', now=0.0)
sequencer.join('AC2', eta=200.0, wake='L', now=0.0)
check('pilots tracked', set(sequencer.pilots) == {'AC1', 'AC2'})
point = sequencer.update_position('AC1',
                                  *geometry.latlon(geometry.abeam
                                                   + geometry.u * 0.3),
                                  height_ft=1435.0, speed_kt=110.0, now=1.0)
check('leg from position', sequencer.pilots['AC1'].leg == DOWNWIND,
      f"-> {sequencer.pilots['AC1'].leg}")
check('position update returns a local point', point is not None)

landing = sequencer.record_landing('AC1', 50.0)
check('landing recorded', landing is not None and landing['uncleared'] is False)
check('runway blocked after the landing', sequencer.runway_free_at > 50.0,
      f'-> {sequencer.runway_free_at}')
check('pattern time measured', landing['pattern_s'] == 50.0,
      f"-> {landing['pattern_s']}")
check('pilot removed after landing', 'AC1' not in sequencer.pilots)
metrics = sequencer.metrics()
check('metrics identify the pilot model', metrics['algorithm'] == 'RULES')
check('pattern manoeuvre counters present',
      {'extends', 'orbits', 'avg_pattern_s'} <= set(metrics))

print('\nPATTERN CHECKS', 'PASSED' if ok else 'FAILED')
sys.exit(0 if ok else 1)
