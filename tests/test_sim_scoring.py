"""Simulation scoring: grade a sim run against its own landings.

The simulation knows when every aircraft landed. Scoring uses that *after* the
run, and only for aircraft the station could actually observe (ADS-B equipped or
radio-visible), so silent unequipped traffic is never graded. The engine still
receives observations only.

Run:  python tests/test_sim_scoring.py
"""

from __future__ import annotations

import dataclasses
import inspect
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from harness import Checker                                     # noqa: E402
from skynexius.cli import run_source                            # noqa: E402
from skynexius.engine import Engine                             # noqa: E402
from skynexius.engine import config as cfg                      # noqa: E402
from skynexius.engine.metrics import (RunRecord, TruthView,     # noqa: E402
                                      evaluate_run)
from skynexius.engine.types import Observation                  # noqa: E402
from skynexius.sources.sensor import (SensorModel, SensorSettings,  # noqa: E402
                                      TruthAircraft)
from skynexius.sources.sim_source import SimSource              # noqa: E402
from skynexius.storage import queries                           # noqa: E402


def _run(adsb_fraction: float, silent_fraction: float, seed: int = 0,
         duration_s: float = 420.0, headway_s: float = 60.0):
    """Run one simulation and return (source, engine, frames, result)."""
    airport = cfg.get_airport()
    settings = cfg.EngineSettings()
    source = SimSource(airport=airport, settings=settings, seed=seed,
                       duration_s=duration_s, headway_s=headway_s,
                       sensor_settings=SensorSettings(
                           adsb_fraction=adsb_fraction,
                           silent_fraction=silent_fraction))
    engine = Engine(airport, settings, seed=seed)
    frames = run_source(source, engine)
    truth = TruthView(landings=source.truth_landings(), source='simulation')
    result = evaluate_run(RunRecord(frames=frames, truth=truth,
                                    settings=settings, seed=seed,
                                    source_kind='SIM'))
    return source, engine, frames, result



def main() -> int:
    checker = Checker('SIM-SCORING')
    check = checker.check

    # --- exclusion: nothing observable -> nothing to grade -----------------
    source, _engine, _frames, result = _run(adsb_fraction=0.0,
                                            silent_fraction=1.0)
    check('the simulation really landed aircraft',
          len(source.sim.landings) >= 2, f'-> {len(source.sim.landings)}')
    check('silent unequipped traffic is not graded',
          source.truth_landings() == {}, f'-> {source.truth_landings()}')
    check('an unobservable run reports no_truth',
          result['status'] == 'no_truth', f"-> {result['status']}")

    # --- inclusion: everything observable -> everything graded -------------
    source, _engine, _frames, result = _run(adsb_fraction=1.0,
                                            silent_fraction=0.0)
    everything = dict(source.sim.landings)
    check('fully equipped traffic is graded',
          source.truth_landings() == everything,
          f'-> {len(source.truth_landings())} of {len(everything)}')
    check('an observable run is scored', result['status'] == 'ok',
          f"-> {result['status']}")
    check('scoring reports order accuracy',
          'landing_order_accuracy' in result and
          'landing_order_accuracy_common' in result,
          f"-> {sorted(k for k in result if 'accuracy' in k)}")
    check('the scored run names its observed order',
          result.get('observed_order') == [name for name, _ in
                                           sorted(everything.items(),
                                                  key=lambda item: item[1])],
          f"-> {result.get('observed_order')}")

    # --- partial: a subset, never a superset -------------------------------
    source, _engine, _frames, result = _run(adsb_fraction=0.5,
                                            silent_fraction=0.2)
    graded = source.truth_landings()
    check('graded landings are a subset of the simulation landings',
          set(graded) <= set(dict(source.sim.landings)),
          f'-> {sorted(graded)} vs {sorted(dict(source.sim.landings))}')
    check('a partially observable run is still scored',
          result['status'] == 'ok', f"-> {result['status']}")

    # --- determinism -------------------------------------------------------
    first = _run(adsb_fraction=0.5, silent_fraction=0.1, seed=7)
    second = _run(adsb_fraction=0.5, silent_fraction=0.1, seed=7)
    check('the same seed grades the same aircraft',
          first[0].truth_landings() == second[0].truth_landings())
    check('the same seed produces the same metrics', first[3] == second[3])

    # --- the accessor cannot perturb the run -------------------------------
    sensor = SensorModel(SensorSettings(adsb_fraction=0.5), seed=3)
    sensor.observe([TruthAircraft(track_id='A1', callsign='A1', lat_deg=39.0,
                                  lon_deg=-75.7, alt_ft=1000.0, gs_kt=90.0,
                                  trk_deg=90.0, vs_fpm=0.0, leg='FINAL')], 0.0)
    before = (dict(sensor._adsb), dict(sensor._silent))
    answer = sensor.is_observable('A1')
    sensor.is_observable('NEVER-SEEN')
    after = (dict(sensor._adsb), dict(sensor._silent))
    check('the equipage decision was already made during the run',
          before[0] or before[1], f'-> {before}')
    check('asking about an aircraft draws no randomness',
          before == after, f'-> {before} vs {after}')
    check('the accessor agrees with the run-time decisions',
          answer == (before[0].get('A1', False)
                     or not before[1].get('A1', True)), f'-> {answer}')

    # --- truth stays out of the engine -------------------------------------
    fields = {field.name for field in dataclasses.fields(Observation)}
    check('Observation carries no landing or truth field',
          not any('land' in name or 'truth' in name for name in fields),
          f'-> {sorted(fields)}')
    check('observations never consult the landing truth',
          'truth_landings' not in inspect.getsource(SimSource.observations))

    # --- the statistics tab charts both accuracies -------------------------
    check('the order panel charts the known-aircraft accuracy',
          'landing_order_accuracy_common' in queries.ORDER_METRICS,
          f'-> {queries.ORDER_METRICS}')

    return checker.finish()


if __name__ == '__main__':
    sys.exit(main())
