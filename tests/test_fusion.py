"""Fusion checks: ghosts, measured tracks, association, decay.

Run:  python tests/test_fusion.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from harness import Checker                                     # noqa: E402
from skynexius.engine import config as cfg                      # noqa: E402
from skynexius.engine.airport import PatternGeometry            # noqa: E402
from skynexius.engine.fusion import TrackStore, normalize_leg_call  # noqa: E402
from skynexius.engine.types import ADSB, DOWNWIND, FINAL, RADIO, Observation  # noqa: E402

SETTINGS = cfg.EngineSettings()
GEOMETRY = PatternGeometry(cfg.get_airport('N57'), SETTINGS)
FINAL_POINT = (-0.5 * GEOMETRY.u[0], -0.5 * GEOMETRY.u[1])
ENTRY_POINT = GEOMETRY.entry_join
MID_DOWNWIND = ((GEOMETRY.downwind_start[0] + GEOMETRY.abeam[0]) / 2,
                (GEOMETRY.downwind_start[1] + GEOMETRY.abeam[1]) / 2)


def adsb(name: str, point, now_s: float, alt_ft: float = 1200.0) -> Observation:
    lat, lon = GEOMETRY.to_latlon(point)
    return Observation(track_id=name, received_at_s=now_s, source=ADSB,
                       lat_deg=lat, lon_deg=lon, alt_ft=alt_ft, gs_kt=70.0,
                       trk_deg=226.0, callsign=name, sigma_nm=0.05)


def radio(name: str, leg: str, now_s: float) -> Observation:
    return Observation(track_id=name, received_at_s=now_s, source=RADIO,
                       lat_deg=float('nan'), lon_deg=float('nan'),
                       callsign=name, leg_call=leg, sigma_nm=0.0)


def main() -> int:
    checker = Checker('FUSION')
    check = checker.check

    check('leg words are normalised', normalize_leg_call('short final') == FINAL)
    check('an unknown word is not a leg', normalize_leg_call('turning') is None)
    check('a silent leg call is ignored', normalize_leg_call(None) is None)

    store = TrackStore(GEOMETRY, SETTINGS)
    tracks = store.update(0.0, [adsb('N1', FINAL_POINT, 0.0)])
    check('a measured observation creates a track', len(tracks) == 1)
    check('the track is not a ghost', tracks[0].is_ghost is False)
    check('the track has no radio hint yet', tracks[0].leg_hint is None)

    tracks = store.update(1.0, [radio('N2', 'downwind', 1.0)])
    ghost = next(track for track in tracks if track.is_ghost)
    check('a radio call alone creates a ghost', ghost.is_ghost is True)
    check('the ghost leg hint is DOWNWIND', ghost.leg_hint == DOWNWIND,
          f'-> {ghost.leg_hint}')
    check('the ghost has the downwind uncertainty',
          abs(ghost.sigma_nm - SETTINGS.ghost_sigma_nm[DOWNWIND]) < 1e-9)
    ghost_lat, ghost_lon = GEOMETRY.to_latlon(MID_DOWNWIND)
    check('the ghost sits on the middle of its leg',
          abs(ghost.lat_deg - ghost_lat) < 1e-6
          and abs(ghost.lon_deg - ghost_lon) < 1e-6)

    before = store.states['N1']
    store.update(2.0, [radio('N1', 'base', 2.0)])
    after = store.states['N1']
    check('a radio call adds a hint to a measured track',
          after.leg_hint == 'BASE')
    check('a radio call never moves a measured track',
          after.lat_deg == before.lat_deg and after.lon_deg == before.lon_deg)

    # Ghost first, measurement second: the ghost is promoted, not duplicated.
    store = TrackStore(GEOMETRY, SETTINGS)
    store.update(0.0, [radio('N3', 'downwind', 0.0)])
    store.update(1.0, [adsb('N3', MID_DOWNWIND, 1.0, alt_ft=1435.0)])
    check('a ghost and its measurement become one track',
          len([t for t in store.states.values()
               if t.callsign == 'N3']) == 1)
    check('the promoted track is measured', store.states['N3'].is_ghost is False)
    check('the merge keeps the radio hint',
          store.states['N3'].leg_hint == DOWNWIND)
    check('the merge is counted', store.counters['merges'] == 1)

    store = TrackStore(GEOMETRY, SETTINGS)
    store.update(0.0, [radio('N4', 'final', 0.0)])
    tracks = store.update(1.0, [adsb('N4', ENTRY_POINT, 1.0, alt_ft=1435.0)])
    n4 = [track for track in tracks if track.callsign == 'N4']
    check('a call outside the association gate leaves one identity',
          len(n4) == 1, f'-> {[(t.callsign, t.is_ghost) for t in n4]}')
    check('the measurement supersedes the ghost outside the gate',
          bool(n4) and n4[0].is_ghost is False)
    check('the identity conflict is counted',
          store.counters['identity_conflicts'] == 1)

    ghost_store = TrackStore(GEOMETRY, SETTINGS)
    ghost_store.update(0.0, [radio('N5', 'final', 0.0)])
    ghost_store.update(SETTINGS.ghost_ttl_s + 1.0, [])
    check('a ghost expires after its TTL', ghost_store.states == {})

    measured_store = TrackStore(GEOMETRY, SETTINGS)
    measured_store.update(0.0, [adsb('N6', FINAL_POINT, 0.0)])
    measured_store.update(SETTINGS.adsb_timeout_s + 1.0, [])
    check('a measured track expires after its timeout',
          measured_store.states == {})

    store = TrackStore(GEOMETRY, SETTINGS)
    store.update(0.0, [radio('N7', 'downwind', 0.0)])
    track = store.states['GHOST:N7'].to_track()
    grown = store.grow_sigma(track, 10.0)
    check('ghost uncertainty grows while the call is not refreshed',
          abs(grown.sigma_nm - (track.sigma_nm
                                + 10.0 * SETTINGS.ghost_sigma_growth_nm_s)) < 1e-9,
          f'-> {grown.sigma_nm:.2f}')

    store = TrackStore(GEOMETRY, SETTINGS)
    far_lat, far_lon = GEOMETRY.to_latlon((20.0, 20.0))
    out = Observation(track_id='N8', received_at_s=0.0, source=ADSB,
                      lat_deg=far_lat, lon_deg=far_lon, callsign='N8')
    check('traffic outside the track radius is ignored',
          store.update(0.0, [out]) == [])
    return checker.finish()


if __name__ == '__main__':
    sys.exit(main())
