"""Identity checks: one track per callsign, measured beats ghost, cap priority.

These are the regression tests for the audit finding F1 (a ghost and a
measurement of the same callsign produced two entries in the landing order and
a meaningless P(A before A)).

Run:  python tests/test_identity.py
"""

from __future__ import annotations

import sys
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from harness import Checker                                     # noqa: E402
from skynexius.engine import Engine, N57, EngineSettings        # noqa: E402
from skynexius.engine import geo                                # noqa: E402
from skynexius.engine.airport import PatternGeometry            # noqa: E402
from skynexius.engine.fusion import TrackStore                  # noqa: E402
from skynexius.engine.types import (ADSB, DOWNWIND, Observation,  # noqa: E402
                                    RADIO)

SETTINGS = EngineSettings()
GEOMETRY = PatternGeometry(N57, SETTINGS)
MID_DOWNWIND = ((GEOMETRY.downwind_start[0] + GEOMETRY.abeam[0]) / 2,
                (GEOMETRY.downwind_start[1] + GEOMETRY.abeam[1]) / 2)
FINAL_1NM = (-GEOMETRY.u[0], -GEOMETRY.u[1])
FINAL_2NM = (-GEOMETRY.u[0] * 2.0, -GEOMETRY.u[1] * 2.0)


def radio(name: str, leg: str, now_s: float) -> Observation:
    return Observation(name, now_s, RADIO, float('nan'), float('nan'),
                       callsign=name, leg_call=leg, sigma_nm=0.0)


def measured(name: str, point, now_s: float, track_id: str | None = None,
             alt_ft: float = 1200.0) -> Observation:
    lat, lon = GEOMETRY.to_latlon(point)
    return Observation(track_id or name, now_s, ADSB, lat, lon,
                       alt_ft=alt_ft, gs_kt=70.0,
                       trk_deg=GEOMETRY.heading_deg, callsign=name,
                       sigma_nm=0.05)


def main() -> int:
    checker = Checker('IDENTITY')
    check = checker.check

    # --- ghost then measurement, farther apart than the gate ----------------
    store = TrackStore(GEOMETRY, SETTINGS)
    store.update(0.0, [radio('N9', 'downwind', 0.0)])
    ghost = store.states['GHOST:N9']
    lat, lon = GEOMETRY.to_latlon(FINAL_1NM)
    separation_nm = geo.distance_nm(ghost.lat_deg, ghost.lon_deg, lat, lon)
    gate_nm = SETTINGS.fusion_gate_sigma * ghost.sigma_nm
    check('the probe is outside the association gate',
          separation_nm > gate_nm, f'-> {separation_nm:.2f} nm > {gate_nm:.2f}')

    tracks = store.update(1.0, [measured('N9', FINAL_1NM, 1.0)])
    check('one aircraft identity means one track', len(tracks) == 1,
          f'-> {[(t.callsign, t.is_ghost) for t in tracks]}')
    check('the measured track wins', tracks[0].is_ghost is False)
    check('the radio leg hint survives the resolution',
          tracks[0].leg_hint == DOWNWIND, f'-> {tracks[0].leg_hint}')
    check('the conflict is counted, not the gate merge',
          store.counters['identity_conflicts'] == 1
          and store.counters['merges'] == 0)

    # --- two measured tracks sharing a callsign ----------------------------
    store = TrackStore(GEOMETRY, SETTINGS)
    store.update(0.0, [measured('N8', FINAL_2NM, 0.0, track_id='A1B2C3')])
    tracks = store.update(1.0, [measured('N8', FINAL_1NM, 1.0,
                                         track_id='N8')])
    check('two measurements of one callsign collapse to the freshest',
          len(tracks) == 1 and tracks[0].track_id == 'N8',
          f'-> {[(t.track_id, t.is_ghost) for t in tracks]}')
    check('the second identity conflict is counted',
          store.counters['identity_conflicts'] == 1)

    # --- the display cap must never prefer a ghost over a measurement ------
    capped = replace(SETTINGS, max_tracks=2)
    store = TrackStore(GEOMETRY, capped)
    lat, lon = GEOMETRY.to_latlon(FINAL_1NM)
    kept = store.update(0.0, [
        radio('A', 'final', 0.0), radio('B', 'base', 0.0),
        Observation('N9', 0.0, ADSB, lat, lon, alt_ft=900.0, gs_kt=70.0,
                    trk_deg=GEOMETRY.heading_deg, callsign='N9')])
    check('a measured track survives a saturated picture',
          any(track.track_id == 'N9' for track in kept),
          f'-> {[(t.track_id, t.is_ghost) for t in kept]}')
    check('at most one ghost is kept when measured traffic needs the slot',
          sum(1 for track in kept if track.is_ghost) <= 1)

    # --- the order invariant, end to end ----------------------------------
    engine = Engine(N57, SETTINGS, seed=0)
    snapshot = engine.update(0.0, [radio('N9', 'DOWNWIND', 0.0)])
    for step in range(1, 5):
        snapshot = engine.update(float(step),
                                 [measured('N9', FINAL_1NM, float(step))])
    check('the order contains the callsign once',
          snapshot.order_ids() == ('N9',), f'-> {snapshot.order_ids()}')
    check('no pair has the same aircraft on both sides',
          all(pair.a != pair.b for pair in snapshot.pairs))
    check('the snapshot publishes the identity counter',
          snapshot.counters.get('identity_conflicts', 0) >= 1)

    engine.reset()
    check('reset clears the identity counter',
          engine.store.counters['identity_conflicts'] == 0)
    return checker.finish()


if __name__ == '__main__':
    sys.exit(main())
