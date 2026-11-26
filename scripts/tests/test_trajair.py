"""Checks for the TrajAir evaluation module (no dataset required).

Run from the repository root:

    python scripts/tests/test_trajair.py

The trajectories are synthetic: three aircraft inbound to one threshold, with
one of them slowing down so that the order predicted at the start is not the
order in which they land. That is the situation the metrics have to catch.
"""
import sys
import tempfile
from pathlib import Path

VERSION_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(VERSION_ROOT.parent))

from scripts.skynnexius import trajair                       # noqa: E402

ok = True


def check(label, condition, detail=''):
    global ok
    ok = ok and bool(condition)
    print(f'{"PASS" if condition else "FAIL"} {label} {detail}')


THRESHOLD = (39.0, -75.0, 226.0)
NM_PER_DEG = 60.0


def sample(time_s, callsign, distance_nm, speed_kt, initial_nm):
    """One synthetic sample: distance north of the threshold, descending."""
    altitude = 1200.0 * max(distance_nm, 0.0) / initial_nm
    return trajair.Sample(time_s, callsign, THRESHOLD[0] + distance_nm / NM_PER_DEG,
                          THRESHOLD[1], altitude, speed_kt, False)


def profile(callsign, initial_nm, speeds):
    """Samples every 10 s while the aircraft closes on the threshold."""
    samples = []
    distance = initial_nm
    time_s = 0.0
    for speed_kt in speeds:
        samples.append(sample(time_s, callsign, distance, speed_kt, initial_nm))
        distance -= speed_kt / 3600.0 * 10.0
        time_s += 10.0
    return samples, distance


# ---------------------------------------------------------------- ordering
check('kendall tau of an identical order is 1',
      trajair.kendall_tau(['A', 'B', 'C'], ['A', 'B', 'C']) == 1.0)
check('kendall tau of a reversed order is -1',
      trajair.kendall_tau(['C', 'B', 'A'], ['A', 'B', 'C']) == -1.0)
check('kendall tau ignores aircraft in only one list',
      trajair.kendall_tau(['A', 'B'], ['A', 'B', 'C']) == 1.0)

# ------------------------------------------------------------ landings
# C starts closest and lands first; A starts furthest but is fast, then slows
# down hard, so it lands last.
samples = []
for callsign, initial, speeds in (
        ('C', 1.0, [90.0] * 12),
        ('B', 2.0, [100.0] * 12),
        ('A', 4.0, [240.0] * 4 + [60.0] * 16)):
    rows, _ = profile(callsign, initial, speeds)
    samples.extend(rows)
samples.sort(key=lambda item: item.time_s)

landings = trajair.landing_events(samples, THRESHOLD, elevation_ft=0.0)
order = trajair.observed_order(landings)
check('three aircraft landed', len(landings) == 3, f'-> {landings}')
check('the closest aircraft lands first', order[0] == 'C', f'-> {order}')
check('the fast-then-slow aircraft lands last', order[-1] == 'A',
      f'-> {order}')

first = trajair.predicted_order(samples, 0.0, THRESHOLD)
check('the initial prediction is a valid ordering',
      sorted(first) == sorted(order), f'-> {first} vs {order}')
check('the initial prediction is not the landing order', first != order,
      f'-> {first}')

# ------------------------------------------------------------- metrics
result = trajair.evaluate_day(samples, THRESHOLD, sample_s=10.0,
                              elevation_ft=0.0)
check('day evaluation has all five metrics',
      all(key in result for key in ('landing_order_accuracy', 'kendall_tau',
                                    'warning_lead_time_s', 'swap_precision',
                                    'swap_recall', 'false_alerts_per_hour')))
check('accuracy is a fraction between 0 and 1',
      result['landing_order_accuracy'] is not None
      and 0.0 <= result['landing_order_accuracy'] <= 1.0,
      f"-> {result['landing_order_accuracy']}")
check('tau is between -1 and 1',
      result['kendall_tau'] is not None
      and -1.0 <= result['kendall_tau'] <= 1.0,
      f"-> {result['kendall_tau']}")
check('the order change was detected (recall > 0)',
      result['swap_recall'] is not None and result['swap_recall'] > 0,
      f"-> {result['swap_recall']}")
check('false alerts are counted per hour',
      result['false_alerts_per_hour'] is not None,
      f"-> {result['false_alerts_per_hour']}")

# --------------------------------------------------------------- loader
with tempfile.TemporaryDirectory() as folder:
    path = Path(folder) / 'trajair_day.csv'
    path.write_text(
        'time,aircraft_type,callsign,latitude,longitude,altitude,groundspeed,'
        'on_ground\n'
        '0,C172,N1,39.0100,-75.0000,1500,90,0\n'
        '10,C172,N1,39.0030,-75.0000,900,90,0\n'
        '20,C172,N1,39.0010,-75.0000,300,85,0\n',
        encoding='utf-8')
    loaded = trajair.load_trajectories(path)
    check('the loader accepts TrajAir column names', len(loaded) == 3,
          f'-> {len(loaded)} rows')
    check('the loader reads the callsign', loaded[0].callsign == 'N1')

    summary = trajair.evaluate_dataset(path, airport='N57', by_day=True)
    check('the dataset summary carries the metric keys',
          all(key in summary for key in ('landing_order_accuracy',
                                         'kendall_tau',
                                         'false_alerts_per_hour',
                                         'per_day')))
    check('one group per day', summary['days'] == 1, f"-> {summary['days']}")

print('\nTRAJAIR CHECKS', 'PASSED' if ok else 'FAILED')
sys.exit(0 if ok else 1)
