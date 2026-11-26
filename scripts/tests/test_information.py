"""Checks for the limited-information (belief) model.

Run from the repository root with:  python scripts/tests/test_information.py
"""
import sys
from pathlib import Path

VERSION_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(VERSION_ROOT.parent))

from scripts.skynnexius.information import (  # noqa: E402
    ADSB, RADIO, VISUAL, Belief, Contact, InformationModel,
    InformationParameters)

ok = True


def check(label, cond, detail=''):
    global ok
    ok = ok and bool(cond)
    print(f'{"PASS" if cond else "FAIL"}  {label} {detail}')


# ------------------------------------------------------- radio behaviour
params = InformationParameters(call_probability=1.0, silent_fraction=0.0,
                               miss_probability=0.0, step_on_window_s=3.0)
model = InformationModel(params, seed=1)
for acid in ('A1', 'A2', 'A3'):
    model.register(acid)
check('nobody is silent with silent_fraction 0', not model.silent,
      f'-> {model.silent}')
heard = model.announce(10.0, 'A1', 'DOWNWIND')
check('a call is heard by the other aircraft',
      sorted(heard) == ['A2', 'A3'], f'-> {heard}')
check('call counted', model.calls_made == 1)

# A second call inside the step-on window is lost
heard = model.announce(11.0, 'A2', 'BASE')
check('overlapping call is stepped on', heard == [] and model.calls_lost == 1,
      f'-> heard {heard}, lost {model.calls_lost}')
heard = model.announce(20.0, 'A2', 'BASE')
check('a later call gets through', sorted(heard) == ['A1', 'A3'], f'-> {heard}')

# Silent aircraft never transmit
quiet = InformationModel(InformationParameters(call_probability=1.0,
                                               silent_fraction=1.0), seed=2)
quiet.register('S1')
quiet.register('S2')
check('silent aircraft make no calls',
      quiet.announce(0.0, 'S1', 'FINAL') == [], f'-> {quiet.silent}')
check('silent aircraft are not heard by anyone', quiet.calls_made == 0)

# Missed calls
deaf = InformationModel(InformationParameters(call_probability=1.0,
                                              miss_probability=1.0), seed=3)
deaf.register('B1')
deaf.register('B2')
check('a missed call updates no belief',
      deaf.announce(1.0, 'B1', 'FINAL') == [])

# Radio switched off
off = InformationModel(InformationParameters(radio_enabled=False), seed=4)
off.register('C1')
check('radi silence when the source is off',
      off.announce(1.0, 'C1', 'FINAL') == [])

# ------------------------------------------------------------- surveillance
surveillance = InformationModel(InformationParameters(adsb_out_fraction=1.0,
                                                      adsb_in_fraction=1.0), seed=5)
surveillance.register('D1')
surveillance.register('D2')
check('ADS-B equipped pairs see each other',
      surveillance.has_adsb('D1', 'D2') and surveillance.has_adsb('D2', 'D1'))

half = InformationModel(InformationParameters(adsb_out_fraction=0.0,
                                              adsb_in_fraction=0.0), seed=6)
half.register('E1')
half.register('E2')
check('no ADS-B means no contact', not half.has_adsb('E1', 'E2'))

vision = InformationModel(InformationParameters(visual_range_nm=1.5,
                                                visual_probability=1.0), seed=7)
check('aircraft inside the visual range are seen', vision.sees_visually(0.8))
check('aircraft outside the visual range are not seen',
      not vision.sees_visually(3.0))
check('distance judgement has an error',
      abs(vision.measured_distance(1.0) - 1.0) <= params.distance_error_nm + 1e-9)

# ---------------------------------------------------------------- beliefs
belief = Belief()
belief.learn(Contact('F1', 'DOWNWIND', 2.0, 0.0, RADIO))
belief.learn(Contact('F2', 'FINAL', 0.6, 0.0, ADSB))
check('ahead picks the closest believed aircraft on final',
      belief.ahead(1.0, 40.0, 1.0).acid == 'F2')
check('an aircraft behind me is not "ahead"',
      belief.ahead(1.0, 40.0, 0.4) is None)
check('beliefs go stale',
      belief.ahead(100.0, 40.0, 1.0) is None, '-> decayed after 40 s')

# A radio call must not overwrite a position that came from surveillance
belief.learn(Contact('F2', 'BASE', 2.0, 5.0, RADIO))
check('radio updates the leg but keeps the measured distance',
      belief.contacts['F2'].distance_nm == 0.6
      and belief.contacts['F2'].leg == 'BASE')

print('\nINFORMATION CHECKS', 'PASSED' if ok else 'FAILED')
sys.exit(0 if ok else 1)
