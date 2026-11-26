"""Real ADS-B traffic layer for BlueSky (OpenSky Network).

This layer turns *real* aircraft into arrivals for the sequencing experiment:
when an aircraft is first seen airborne near the airport, it is created in the
simulation at that position, altitude, speed and on a route to the runway, so
that the FCFS / rule-based sequencer can control it from there.

Two sources:

* ``ADSB LIVE`` - OpenSky Network REST API (needs internet),
* ``ADSB REPLAY <file>`` - a recorded CSV trace. Deterministic, which is what you
  want when comparing algorithms.

The source can also be selected in ``settings.cfg`` with ``adsb_source = 'adsb'``
and ``adsb_trace = 'data/adsb/<file>.csv'``.
"""
import sys
from pathlib import Path

# Repo root (the folder that holds the scripts/ package) for the imports below
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import bluesky as bs
from bluesky import core, stack
from bluesky.network.publisher import state_publisher
from bluesky.tools.aero import ft, kts

from scripts.skynnexius import config as cfg
from scripts.skynnexius.adsb import (OpenSkyClient, arrivals_from_trace,
                                     bbox_around, load_trace)

#: The layer instance, used by the portal.
adsb_layer = None


def init_plugin():
    """BlueSky plugin initialisation."""
    global adsb_layer
    adsb_layer = AdsbLayer()

    config = {
        'plugin_name': 'SKYNEXIUS_ADSB',
        'plugin_type': 'sim',
    }
    return config


class AdsbLayer(core.Entity):
    """Seeds the simulation with real ADS-B arrivals."""

    def __init__(self):
        super().__init__()
        self.mode = 'SIM'                 # SIM | LIVE | REPLAY
        self.source = '-'                 # description of the current source
        self.created = 0                  # aircraft seeded from ADS-B
        self.errors = 0                   # failed feed requests
        self.trace_file = ''
        self._aircraft: list[dict] = []    # first sightings (replay)
        self._seeded: set[str] = set()
        self._trace_start = 0.0

        # Follow the configured traffic source at start-up
        if str(getattr(bs.settings, 'adsb_source', 'sim')).lower() == 'adsb':
            trace = str(getattr(bs.settings, 'adsb_trace', '') or '')
            if trace:
                self.start_replay(trace)
            else:
                self.start_live()

    # ------------------------------------------------------------------
    # Sources
    # ------------------------------------------------------------------
    def start_live(self) -> str:
        """Seed from live OpenSky traffic around the airport."""
        self.mode = 'LIVE'
        self.source = (f'OpenSky live, {cfg.ADSB_SEED_RADIUS_NM:.0f} nm around '
                       f'{cfg.airport()}')
        bs.stack.stack('OP')          # a cold simulation must run to be fed
        return self.source

    def start_replay(self, path: str) -> str:
        """Seed from a recorded trace, one aircraft at a time."""
        resolved = Path(path)
        if not resolved.is_absolute():
            resolved = Path(cfg.PROJECT_ROOT) / resolved
        rows = load_trace(resolved)
        lat, lon = cfg.airport_position(bs.navdb, cfg.airport())
        elevation = cfg.airport_info().get('elevation_ft', 0.0)
        self._aircraft = arrivals_from_trace(
            rows, lat, lon, cfg.ADSB_SEED_RADIUS_NM,
            min_alt_ft=elevation + cfg.ADSB_MIN_ALT_FT,
            max_alt_ft=elevation + cfg.ADSB_MAX_ALT_AGL_FT,
            min_gs_kt=cfg.ADSB_MIN_SPEED_KT,
            local_only=cfg.ADSB_LOCAL_ONLY)
        self._seeded.clear()
        self._trace_start = float(bs.sim.simt)
        self.trace_file = resolved.name
        self.mode = 'REPLAY'
        self.source = (f'trace {resolved.name}, {len(self._aircraft)} aircraft '
                       f'near {cfg.airport()}')
        if not self._aircraft:
            print(f'ADS-B: no local aircraft in {resolved.name}. The trace must '
                  f'contain traffic of this field (registration callsigns, '
                  f'within {cfg.ADSB_SEED_RADIUS_NM:.0f} nm and '
                  f'{cfg.ADSB_MAX_ALT_AGL_FT:.0f} ft AGL); record for hours, not '
                  f'minutes. Overflights can be included by setting '
                  f'ADSB_LOCAL_ONLY = False.')
        bs.stack.stack('OP')          # a cold simulation must run to be fed
        return self.source

    def stop(self) -> str:
        """Stop seeding (back to the scenario traffic)."""
        self.mode = 'SIM'
        self.source = 'scenario'
        return self.source

    # ------------------------------------------------------------------
    # Seeding
    # ------------------------------------------------------------------
    def _unique_callsign(self, callsign: str) -> str:
        base = (callsign or 'ADSB').strip().upper()[:7] or 'ADSB'
        candidate, index = base, 1
        while candidate in bs.traf.id:
            index += 1
            candidate = f'{base[:5]}{index}'
        return candidate

    def seed(self, callsign: str, lat: float, lon: float, alt_ft: float,
             speed_kt: float, track_deg: float = 0.0) -> bool:
        """Create one aircraft on a route to the runway, from ADS-B data."""
        acid = self._unique_callsign(callsign)
        alt_ft = min(max(float(alt_ft), cfg.ADSB_MIN_ALT_FT), 15000.0)
        speed_kt = min(max(float(speed_kt), cfg.ADSB_MIN_SPEED_KT), 320.0)
        thr_lat, thr_lon, _ = cfg.runway_threshold(bs.navdb, cfg.airport(), None)

        before = bs.traf.ntraf
        bs.traf.cre(acid, cfg.ADSB_DEFAULT_TYPE, float(lat), float(lon),
                    float(track_deg) % 360.0, alt_ft * ft, speed_kt * kts)
        if bs.traf.ntraf == before:
            return False
        bs.stack.stack(f'ADDWPT {acid},{thr_lat:.5f},{thr_lon:.5f}',
                       f'LNAV {acid},ON',
                       f'ALT {acid} {alt_ft:.0f}',
                       f'SPD {acid} {speed_kt:.0f}')
        self.created += 1
        return True

    def _seed_row(self, row: dict) -> None:
        key = row.get('callsign') or row.get('icao24') or ''
        if not key or key in self._seeded:
            return
        if self.seed(row['callsign'], row['lat'], row['lon'], row['alt_ft'],
                     row['gs_kt'], row['trk_deg']):
            self._seeded.add(key)

    # ------------------------------------------------------------------
    # BlueSky integration
    # ------------------------------------------------------------------
    @core.timed_function(name='skynexius_adsb.update', dt=5.0)
    def update(self, dt):
        """Feed the simulation from the selected ADS-B source."""
        if self.mode == 'REPLAY':
            elapsed = float(bs.sim.simt) - self._trace_start
            for row in self._aircraft:
                if row['time_s'] <= elapsed:
                    self._seed_row(row)
        elif self.mode == 'LIVE':
            try:
                lat, lon = cfg.airport_position(bs.navdb, cfg.airport())
                client = OpenSkyClient(bbox_around(lat, lon,
                                                   cfg.ADSB_SEED_RADIUS_NM))
                for contact in client.fetch():
                    if contact.on_ground:
                        continue
                    if cfg.ADSB_LOCAL_ONLY and not contact.callsign.upper().startswith('N'):
                        continue          # not traffic of this field
                    elevation = cfg.airport_info().get('elevation_ft', 0.0)
                    if not (elevation + cfg.ADSB_MIN_ALT_FT <= contact.alt_ft
                            <= elevation + cfg.ADSB_MAX_ALT_AGL_FT):
                        continue
                    if contact.gs_kt < cfg.ADSB_MIN_SPEED_KT:
                        continue
                    self._seed_row({'callsign': contact.callsign,
                                    'icao24': contact.icao24,
                                    'lat': contact.lat, 'lon': contact.lon,
                                    'alt_ft': contact.alt_ft,
                                    'gs_kt': contact.gs_kt,
                                    'trk_deg': contact.trk_deg})
            except Exception as error:       # network problems are not fatal
                self.errors += 1
                print('ADS-B feed error:', error)

    @core.timed_function(name='skynexius_adsb.reset', hook='reset')
    def reset(self):
        """Forget the seeded aircraft when the simulation restarts."""
        self._seeded.clear()
        self.created = 0
        self._trace_start = float(bs.sim.simt)

    @state_publisher(topic='SKY_ADSB', dt=2000)
    def publish(self):
        """Published ADS-B source state."""
        return {'mode': self.mode, 'source': self.source,
                'created': self.created, 'errors': self.errors,
                'aircraft': len(self._aircraft)}

    # ------------------------------------------------------------------
    # Stack command
    # ------------------------------------------------------------------
    @stack.command(name='ADSB')
    def adsb(self, action: 'txt' = '', path: 'string' = ''):
        """ADSB: show or change the ADS-B traffic source.

            Arguments:
            - action: nothing (status), LIVE, REPLAY or OFF
            - path: trace file for REPLAY (relative to the scripts folder)
        """
        action = action.strip().upper()
        if not action:
            return True, (f'ADS-B source: {self.mode} ({self.source}), '
                          f'{self.created} aircraft seeded, {self.errors} errors')
        if action == 'LIVE':
            return True, 'ADS-B: ' + self.start_live()
        if action == 'REPLAY':
            if not path:
                return False, 'Usage: ADSB REPLAY <trace.csv>'
            try:
                return True, 'ADS-B: ' + self.start_replay(path)
            except FileNotFoundError:
                return False, f'ADS-B: trace file not found: {path}'
        if action == 'OFF':
            return True, 'ADS-B: ' + self.stop()
        return False, 'Usage: ADSB [LIVE | REPLAY <file> | OFF]'

