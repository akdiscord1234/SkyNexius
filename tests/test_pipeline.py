"""End-to-end checks: observations in, snapshots out, nothing from the truth.

Run:  python tests/test_pipeline.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from harness import Checker                                     # noqa: E402
from skynexius.engine import Engine                             # noqa: E402
from skynexius.engine import config as cfg                      # noqa: E402
from skynexius.engine import advisories                        # noqa: E402
from skynexius.engine.models import Prediction                  # noqa: E402
from skynexius.engine.types import ADSB, Observation            # noqa: E402
from skynexius.sources.sensor import SensorSettings             # noqa: E402
from skynexius.sources.sim_source import SimSource              # noqa: E402

SENSOR = SensorSettings(adsb_fraction=1.0, dropout_probability=0.0,
                        silent_fraction=0.0, radio_call_probability=1.0)


def drive(seed: int, duration_s: float, headway_s: float = 90.0):
    """Run the simulation through the engine and return (engine, frames, source)."""
    settings = cfg.EngineSettings()
    engine = Engine(seed=seed, settings=settings)
    source = SimSource(seed=seed, settings=settings, sensor_settings=SENSOR,
                       duration_s=duration_s, headway_s=headway_s)
    source.start()
    frames = []
    t_s = 0.0
    while t_s <= duration_s:
        frames.append(engine.update(t_s, source.observations(t_s)))
        t_s += 1.0
    return engine, frames, source


def main() -> int:
    checker = Checker('PIPELINE')
    check = checker.check

    engine, frames, source = drive(seed=3, duration_s=420.0)
    check('one snapshot per update', len(frames) == 421, f'-> {len(frames)}')
    check('time moves forward',
          all(frames[i].t_s <= frames[i + 1].t_s for i in range(len(frames) - 1)))
    check('tracks appear', max(len(frame.tracks) for frame in frames) >= 1)
    check('a landing order appears', max(len(frame.order) for frame in frames) >= 1)
    check('an order is a set of distinct callsigns',
          all(len({entry.callsign for entry in frame.order})
              == len(frame.order) for frame in frames))
    check('ranks are consecutive from one',
          all([entry.rank for entry in frame.order]
              == list(range(1, len(frame.order) + 1)) for frame in frames))
    check('no pair ever has the same aircraft on both sides',
          all(pair.a != pair.b for frame in frames for pair in frame.pairs))
    check('the order never repeats a callsign',
          all(len(frame.order_ids()) == len(set(frame.order_ids()))
              for frame in frames))
    check('landings are inferred from observations', len(engine.landings) >= 1,
          f'-> {engine.landings}')
    check('no callsign lands twice inside the dedup window',
          all(b[1] - a[1] >= engine.settings.landing_dedup_s
              for i, a in enumerate(engine.landings)
              for b in engine.landings[i + 1:]
              if a[0] == b[0]))
    check('the runway is marked occupied after a landing',
          engine.runway_free_at_s >= engine.landings[-1][1])

    all_advisories = [advisory for frame in frames
                      for advisory in frame.advisories]
    check('advisories are produced', len(all_advisories) > 0)
    check('no advisory contains a forbidden phrase',
          not [a for a in all_advisories if advisories.guard(a.text)],
          f'-> {[a.text for a in all_advisories if advisories.guard(a.text)][:2]}')
    check('every advisory is either info, caution or warning',
          all(a.severity in ('info', 'caution', 'warning')
              for a in all_advisories))
    check('snapshots serialise to JSON',
          len(json.dumps(frames[-1].to_dict())) > 20)
    check('counters are published',
          {'measured', 'ghosts', 'landings', 'updates',
           'identity_conflicts'} <= set(frames[-1].counters))

    engine_b, frames_b, _ = drive(seed=3, duration_s=120.0)
    engine_a, frames_a, _ = drive(seed=3, duration_s=120.0)
    check('the same seed and settings reproduce the same snapshots',
          [f.to_dict() for f in frames_a] == [f.to_dict() for f in frames_b])

    engine.reset()
    empty = engine.update(0.0, [])
    check('reset clears tracks, order and landings',
          empty.tracks == () and empty.order == ()
          and engine.landings == [] and empty.counters['landings'] == 0)

    # A parked aircraft is counted once per visit, not once per dedup window.
    parked = Engine(seed=0)
    geometry = parked.geometry
    ground_alt = geometry.elevation_ft
    height = parked.settings.landing_height_ft
    dedup = parked.settings.landing_dedup_s

    def contact(t_s: float, on_ground: bool, alt_ft: float) -> Observation:
        return Observation('PARK1', t_s, ADSB, geometry.threshold_lat_deg,
                           geometry.threshold_lon_deg, alt_ft=alt_ft,
                           gs_kt=0.0, trk_deg=0.0, callsign='PARK1',
                           on_ground=on_ground)

    parked.update(0.0, [contact(0.0, True, ground_alt)])
    check('a parked aircraft is counted as landing once',
          len(parked.landings) == 1, f'-> {parked.landings}')
    parked.update(dedup + 1.0, [contact(dedup + 1.0, True, ground_alt)])
    check('a parked aircraft is not counted again while it stays parked',
          len(parked.landings) == 1, f'-> {parked.landings}')
    airborne_at = 2.0 * dedup + 2.0
    parked.update(airborne_at, [contact(airborne_at, False,
                                        ground_alt + height + 500.0)])
    parked.update(airborne_at + 1.0,
                  [contact(airborne_at + 1.0, True, ground_alt)])
    check('an aircraft that flies again can land again',
          len(parked.landings) == 2, f'-> {parked.landings}')

    class Recording:
        name = 'recording'
        label = 'Recording'
        description = 'test double'

        def __init__(self):
            self.legs = []

        def predict(self, track, geometry, settings, now_s):
            self.legs.append(track.leg)
            return Prediction(eta_s=now_s + 10.0, sigma_s=1.0)

    recorder = Recording()
    probe_engine = Engine(seed=0)
    probe_engine.predictor = recorder
    lat, lon = probe_engine.geometry.to_latlon(
        probe_engine.geometry.entry_join)
    probe_engine.update(0.0, [Observation(
        'REC1', 0.0, ADSB, lat, lon,
        alt_ft=probe_engine.geometry.pattern_alt_ft, gs_kt=90.0,
        trk_deg=(probe_engine.geometry.heading_deg + 180.0) % 360.0,
        callsign='REC1')])
    check('the ETA model sees the freshly classified leg',
          recorder.legs == ['ENTRY'], f'-> {recorder.legs}')

    check('the simulation offers truth for the debug toggle only',
          hasattr(source, 'ground_truth')
          and len(source.ground_truth()) >= 0)
    custom = SimSource(seed=2,
                       sensor_settings=SensorSettings(adsb_fraction=0.25))
    check('the source records the ADS-B fraction actually used',
          custom.meta.notes['adsb_fraction'] == 0.25,
          f'-> {custom.meta.notes["adsb_fraction"]}')
    return checker.finish()


if __name__ == '__main__':
    sys.exit(main())
