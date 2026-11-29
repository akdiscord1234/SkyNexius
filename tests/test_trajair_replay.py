"""Trajectory replay checks: loader, 1 Hz timeline, truth derivation.

Run:  python tests/test_trajair_replay.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from harness import Checker                                     # noqa: E402
from skynexius.engine import config as cfg                      # noqa: E402
from skynexius.engine import geo                               # noqa: E402
from skynexius.sources.trajair import (Sample, TrajAirReplay,  # noqa: E402
                                       is_raw_trajair, load_trajectories,
                                       truth_from_samples)

SETTINGS = cfg.EngineSettings()
AIRPORT = cfg.get_airport('N57')
KBTP = cfg.get_airport('KBTP')
REAL_TRACE = ROOT / 'data' / 'traces' / 'n57_trace.csv'
REAL_RAW = (ROOT / 'data' / 'trajair' / '7days1' / 'raw_data'
            / '09-18-20_adsb' / '1.csv')

TRAJAIR_HEADER = ('time,aircraft_type,callsign,latitude,longitude,altitude,'
                  'groundspeed,on_ground\n')

RAW_HEADER = 'ID,Time,Date,Altitude,Speed,Heading,Lat,Lon,Tail,Metar\n'


def raw_row(stamp: str, date: str, alt_agl: float, speed: float,
            heading: float, distance_nm: float, tail: str) -> str:
    """One published TrajAir raw row, ``distance_nm`` north of the threshold."""
    lat = KBTP.threshold_lat_deg + distance_nm / 60.0
    return (f'1,{stamp},{date},{alt_agl},{speed},{heading},'
            f'{lat:.6f},{KBTP.threshold_lon_deg:.6f},{tail},KBTP\n')


def sample(t_s: float, name: str, distance_nm: float,
           alt_ft: float) -> Sample:
    lat = AIRPORT.threshold_lat_deg + distance_nm / 60.0
    return Sample(t_s, name, lat, AIRPORT.threshold_lon_deg, alt_ft,
                  70.0, 180.0, False)


def main() -> int:
    checker = Checker('TRAJ REPLAY')
    check = checker.check

    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / 'day.csv'
        path.write_text(TRAJAIR_HEADER +
                        '0,C172,N1,39.0100,-75.0000,1500,90,0\n'
                        '10,C172,N1,39.0030,-75.0000,900,90,0\n'
                        '20,C172,N1,39.0010,-75.0000,300,85,0\n',
                        encoding='utf-8')
        loaded = load_trajectories(path)
        check('the loader accepts TrajAir column names', len(loaded) == 3)
        check('the loader reads the callsign', loaded[0].callsign == 'N1')
        check('the loader sorts by time',
              loaded[0].time_s <= loaded[-1].time_s)

        wrong = Path(folder) / 'wrong.csv'
        wrong.write_text('time,callsign,altitude\n0,N1,1000\n', encoding='utf-8')
        try:
            load_trajectories(wrong)
            missing_raised = False
        except ValueError as error:
            missing_raised = 'lat' in str(error) or 'lon' in str(error)
        check('a file without coordinates is rejected', missing_raised)

    # 1 Hz replay: three samples 0.5 s apart become two observations.
    samples = [sample(0.0, 'N2', 3.0, 1400.0), sample(0.5, 'N2', 2.9, 1350.0),
               sample(1.0, 'N2', 2.8, 1300.0)]
    replay = TrajAirReplay(samples=samples, settings=SETTINGS, airport=AIRPORT)
    replay.start()
    batch = replay.observations(5.0)
    check('the replay downsamples to 1 Hz', len(batch) == 2, f'-> {len(batch)}')
    check('every replay observation carries a position',
          all(not (observation.lat_deg != observation.lat_deg)
              for observation in batch))
    check('the replay meta has a duration',
          replay.meta.end_s is not None and replay.meta.end_s > 0)
    check('the replay finishes', replay.finished)

    ground = [Sample(0.0, 'N3', AIRPORT.threshold_lat_deg,
                     AIRPORT.threshold_lon_deg, 435.0, 5.0, 0.0, True)]
    without = TrajAirReplay(samples=ground, settings=SETTINGS, airport=AIRPORT)
    without.start()
    check('ground rows are skipped by default',
          without.observations(5.0) == [])
    with_ground = TrajAirReplay(samples=ground, settings=SETTINGS,
                               airport=AIRPORT, include_ground=True)
    with_ground.start()
    check('ground rows can be included explicitly',
          len(with_ground.observations(5.0)) == 1)

    # Truth: three profiles, C lands first, A lands last.
    profiles = []
    landings = {'A': [(0.0, 2.5, 2200.0), (10.0, 1.8, 1600.0),
                      (20.0, 0.8, 600.0)],
                'B': [(0.0, 1.6, 1300.0), (10.0, 0.4, 520.0)],
                'C': [(5.0, 0.3, 500.0)]}
    for name, rows in landings.items():
        for t_s, distance_nm, alt_ft in rows:
            profiles.append(sample(t_s, name, distance_nm, alt_ft))
    truth = truth_from_samples(profiles, AIRPORT, SETTINGS)
    check('the observed order is derived from the trajectories',
          truth.order == ['C', 'B', 'A'], f'-> {truth.order}')
    check('truth records one landing time per aircraft',
          set(truth.landings) == {'A', 'B', 'C'})

    # ---------------------------------------------------------------- raw layout
    check('the published raw header is recognised',
          is_raw_trajair(RAW_HEADER.strip().split(',')))
    check('the project trace header is not read as raw',
          not is_raw_trajair(TRAJAIR_HEADER.strip().split(',')))
    check('an empty header is not read as raw', not is_raw_trajair(None))

    with tempfile.TemporaryDirectory() as folder:
        raw = Path(folder) / '1.csv'
        raw.write_text(RAW_HEADER
                       + raw_row('23:58:00', '09/18/2020', 1000, 90, 180, 2.0, 'N123AB')
                       + raw_row('23:58:10', '09/18/2020', 800, 85, 180, 1.5, 'N123AB')
                       + raw_row('23:58:20', '09/18/2020', 500, 70, 180, 0.5, 'N123AB')
                       + raw_row('23:58:30', '09/18/2020', 400, 55, 180, 0.2, 'N123AB')
                       + raw_row('00:00:00', '09/19/2020', 400, 20, 180, 0.2, 'N123AB')
                       + raw_row('23:58:00', '09/18/2020', 0, 0, 0, 0.3, 'N999ZZ'),
                       encoding='utf-8')
        rows = load_trajectories(raw, KBTP)
        check('the raw adapter keeps only aircraft that flew', len(rows) == 5,
              f'-> {len(rows)}')
        check('the raw adapter reads Tail as the callsign',
              {row.callsign for row in rows} == {'N123AB'})
        check('the raw adapter spans midnight on the Date column',
              rows[0].time_s == 0.0 and rows[-1].time_s == 120.0,
              f'-> {rows[0].time_s}..{rows[-1].time_s}')
        check('the raw adapter converts AGL to feet MSL',
              abs(rows[0].alt_ft - (1000.0 + KBTP.elevation_ft)) < 1e-6,
              f'-> {rows[0].alt_ft}')
        check('the raw adapter carries speed and heading',
              rows[0].gs_kt == 90.0 and rows[0].trk_deg == 180.0)
        check('the airborne approach is not marked on the ground',
              not rows[0].on_ground and not rows[2].on_ground)
        check('the slow contact at the threshold is marked on the ground',
              rows[3].on_ground and rows[4].on_ground)

        climb = Path(folder) / 'departure.csv'
        climb.write_text(RAW_HEADER
                         + raw_row('10:00:00', '09/18/2020', 200, 40, 80, 0.2, 'N456CD')
                         + raw_row('10:00:10', '09/18/2020', 400, 60, 80, 0.15, 'N456CD')
                         + raw_row('10:00:20', '09/18/2020', 700, 80, 80, 0.3, 'N456CD'),
                         encoding='utf-8')
        departing = load_trajectories(climb, KBTP)
        check('a departure loses its taxi rows', len(departing) == 2,
              f'-> {len(departing)}')
        check('a climbing contact at the threshold is not a landing',
              not any(row.on_ground for row in departing))

    # ------------------------------------------------------------- window clipping
    window = [sample(0.0, 'N4', 3.0, 1400.0), sample(10.0, 'N4', 2.0, 1200.0),
              sample(20.0, 'N4', 1.0, 900.0), sample(30.0, 'N4', 0.4, 600.0)]
    clipped = TrajAirReplay(samples=window, settings=SETTINGS, airport=AIRPORT,
                            start_s=10.0, duration_s=10.0)
    check('a time window keeps only the samples inside it',
          len(clipped.samples) == 2, f'-> {len(clipped.samples)}')
    check('a time window re-bases the first sample to zero',
          clipped.samples[0].time_s == 0.0 and clipped.samples[-1].time_s == 10.0,
          f'-> {clipped.samples[0].time_s}..{clipped.samples[-1].time_s}')

    if REAL_TRACE.exists():
        replay = TrajAirReplay(REAL_TRACE, settings=SETTINGS, airport=AIRPORT)
        replay.start()
        check('the recorded N57 trace loads with a dataset hash',
              len(replay.meta.dataset_hash) == 16, f'-> {replay.meta.dataset_hash}')
        observations = replay.observations(1.0e6)
        check('the recorded trace produces observations', len(observations) > 0,
              f'-> {len(observations)}')
        check('the recorded trace is inside the field radius',
              all(geo.distance_nm(observation.lat_deg, observation.lon_deg,
                                  AIRPORT.threshold_lat_deg,
                                  AIRPORT.threshold_lon_deg)
                  <= SETTINGS.track_radius_nm
                  for observation in observations))
    else:
        print('SKIP  data/traces/n57_trace.csv not present')

    if REAL_RAW.exists():
        raw_replay = TrajAirReplay(REAL_RAW, settings=SETTINGS, airport=KBTP)
        raw_replay.start()
        check('the published raw day file loads with a dataset hash',
              len(raw_replay.meta.dataset_hash) == 16,
              f'-> {raw_replay.meta.dataset_hash}')
        raw_rows = raw_replay.observations(1.0e9)
        check('the published raw day file produces observations',
              len(raw_rows) > 0, f'-> {len(raw_rows)}')
        check('the published raw day file is read as KBTP',
              raw_replay.meta.notes.get('airport') == 'KBTP')
        check('the published raw day file stays inside the field radius',
              all(geo.distance_nm(observation.lat_deg, observation.lon_deg,
                                  KBTP.threshold_lat_deg,
                                  KBTP.threshold_lon_deg)
                  <= SETTINGS.track_radius_nm
                  for observation in raw_rows))
    else:
        print('SKIP  data/trajair/7days1/raw_data/09-18-20_adsb/1.csv not present')
    return checker.finish()


if __name__ == '__main__':
    sys.exit(main())
