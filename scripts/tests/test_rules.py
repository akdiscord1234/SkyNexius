"""Checks for the rule-based sequencing layer (no BlueSky needed).

Run from the repository root with:  python scripts/tests/test_rules.py
"""
import sys
from pathlib import Path

VERSION_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(VERSION_ROOT.parent))

from scripts.skynnexius.rules import (  # noqa: E402
    CONTINUE, GO_AROUND, HOLD, ORDER, PATH, PROMOTE, SET_SPEED, SPEED,
    Decision, RuleContext, RuleEngine, RuleParameters, RuleBasedSequencer, Ship,
    default_rules)

ok = True


def check(label, cond, detail=''):
    global ok
    ok = ok and bool(cond)
    print(f'{"PASS" if cond else "FAIL"}  {label} {detail}')


def context(**kwargs):
    own = kwargs.pop('own', {})
    defaults = dict(acid='T1', wake='M', eta=100.0, slot=100.0, distance_nm=20.0,
                    height_ft=6000.0, speed_kt=220.0, position=1)
    defaults.update(own)
    ship = Ship(**defaults)
    leader = kwargs.pop('leader', None)
    return RuleContext(now=kwargs.pop('now', 0.0), own=ship, leader=leader,
                       required_gap_s=kwargs.pop('gap', 72.0),
                       params=kwargs.pop('params', RuleParameters()))


# ------------------------------------------------------------- rule engine
engine = RuleEngine()
check('nine rules in the catalogue', len(engine.rules) == 9,
      f'-> {[r.name for r in engine.rules]}')
check('rule sources are documented',
      all(rule.source for rule in engine.rules))

# PATH slot: a delay beyond speed authority means holding
decisions = engine.evaluate(context(now=0.0, own={'slot': 500.0, 'eta': 100.0}),
                            (PATH,))
check('hold rule fires for a large delay',
      decisions[0].action == HOLD and decisions[0].rule == 'absorb_by_holding',
      f'-> {decisions[0].rule}')

# ... and a small delay keeps the approach
decisions = engine.evaluate(context(now=0.0, own={'slot': 130.0, 'eta': 100.0}),
                            (PATH,))
check('small delay continues the approach',
      decisions[0].action == CONTINUE and decisions[0].rule == 'keep_approaching')

# A holding aircraft resumes when the delay is absorbed
decisions = engine.evaluate(
    context(now=0.0, own={'slot': 110.0, 'eta': 100.0, 'holding': 1}),
    (PATH,))
check('holding aircraft resumes when the delay is gone',
      decisions[0].rule == 'resume_approach')

# Close to the threshold with a slot still in the future -> go around
decisions = engine.evaluate(
    context(now=0.0, own={'distance_nm': 1.0, 'slot': 60.0, 'eta': 20.0}),
    (PATH,))
check('go-around when the slot cannot be made',
      decisions[0].action == GO_AROUND and decisions[0].rule == 'lose_spacing')

# ... but an aircraft that is on time is not sent around
decisions = engine.evaluate(
    context(now=0.0, own={'distance_nm': 1.5, 'speed_kt': 150.0,
                          'slot': 36.0, 'eta': 36.0}), (PATH,))
check('on-time aircraft keeps the approach',
      decisions[0].rule != 'lose_spacing', f'-> {decisions[0].rule}')

# SPEED slot: stabilised approach wins close in
decisions = engine.evaluate(context(own={'distance_nm': 3.0, 'slot': 60.0}),
                            (SPEED,))
check('stabilised speed on final',
      decisions[0].rule == 'stabilise'
      and decisions[0].speed_kt == RuleParameters().min_speed_kt)

# A follower that would overtake is slowed, not allowed to pass
leader = Ship(acid='L1', wake='M', eta=110.0, slot=110.0, distance_nm=12.0,
              height_ft=4000.0, speed_kt=180.0, position=1)
decisions = engine.evaluate(
    context(own={'position': 2, 'eta': 30.0, 'slot': 110.0},
            leader=leader, gap=72.0), (SPEED,))
check('no-overtaking rule slows the follower',
      decisions[0].rule == 'would_overtake', f'-> {decisions[0].rule}')

# Metering when nothing else applies
decisions = engine.evaluate(
    context(own={'distance_nm': 15.0, 'slot': 400.0, 'eta': 100.0}, now=0.0),
    (SPEED,))
check('metering speed computed',
      decisions[0].rule == 'needs_metering' and 150 <= decisions[0].speed_kt <= 260,
      f'-> {decisions[0].speed_kt:.0f} kt')

# ORDER slot: declared priority promotes
decisions = engine.evaluate(
    context(own={'position': 2, 'priority': True}), (ORDER,))
check('priority promotes', decisions[0].action == PROMOTE
      and decisions[0].rule == 'declare_priority')

# ORDER slot: fairness cap promotes a starved aircraft
decisions = engine.evaluate(
    context(own={'position': 2, 'slot': 2000.0, 'eta': 100.0}), (ORDER,))
check('fairness cap promotes', decisions[0].rule == 'fairness_cap')


# ------------------------------------------------------- sequencer behaviour
def sequencer():
    return RuleBasedSequencer(runway='27R', now=0.0)


seq = sequencer()
seq.join('A1', eta=100.0, wake='M', now=0.0, distance_nm=20.0,
         height_ft=6000.0, speed_kt=240.0)
seq.join('A2', eta=140.0, wake='M', now=0.0, distance_nm=25.0,
         height_ft=7000.0, speed_kt=240.0)
seq.join('A3', eta=180.0, wake='M', now=0.0, distance_nm=30.0,
         height_ft=8000.0, speed_kt=240.0)
slots = seq.sequence(now=0.0)
check('arrival order kept without a rule firing',
      [slot.acid for slot in slots] == ['A1', 'A2', 'A3'])
check('a decision exists per aircraft',
      set(seq.decisions) == {'A1', 'A2', 'A3'})
check('metrics identify the algorithm', seq.metrics()['algorithm'] == 'RULES')

check('priority can be declared', seq.declare_priority('A3'))
seq.sequence(now=1.0)
check('priority aircraft moved up', seq.position('A3') == 2,
      f'-> position {seq.position("A3")}')
seq.sequence(now=2.0)
check('priority aircraft reaches the front', seq.position('A3') == 1)
check('promotions counted', seq.metrics()['promotions'] >= 2)
check('audit records the promotion',
      any(item['rule'] == 'declare_priority' for item in seq.audit))
check('sequence change measured', seq.metrics()['sequence_changes'] >= 1,
      f"-> {seq.metrics()['sequence_changes']}")

# Go around: too close to the threshold to make the slot behind the leader
seq2 = sequencer()
seq2.join('B0', eta=5.0, wake='M', now=0.0, distance_nm=0.5,
          height_ft=300.0, speed_kt=150.0)
seq2.join('B1', eta=20.0, wake='M', now=0.0, distance_nm=1.0,
          height_ft=500.0, speed_kt=150.0)
seq2.join('B2', eta=200.0, wake='M', now=0.0, distance_nm=25.0,
          height_ft=7000.0, speed_kt=240.0)
seq2.sequence(now=0.0)
check('go-around executed', seq2.pop_go_arounds() == ['B1'])
check('leader keeps the approach', seq2.position('B0') == 1)
check('go-around counted', seq2.metrics()['go_arounds'] == 1)
check('audit records the go-around',
      any(item['rule'] == 'lose_spacing' for item in seq2.audit))
check('re-entry blocked during the re-entry window',
      seq2.join('B1', eta=30.0, now=5.0) == 0)
check('re-entry allowed afterwards',
      seq2.join('B1', eta=30.0, now=500.0) > 0,
      f"-> position {seq2.position('B1')}")

# State carries the rule set and the audit trail for the portal
state = seq.state(now=3.0, fuel_total=10.0, fuel_holding=1.0)
check('state reports the algorithm', state['algorithm'] == 'RULES')
check('state reports the rule set', len(state['rules']) == 9)
check('state reports metrics', 'promotions' in state['metrics'])
check('state reports the audit trail', isinstance(state['audit'], list))

print('\nRULE CHECKS', 'PASSED' if ok else 'FAILED')
sys.exit(0 if ok else 1)
