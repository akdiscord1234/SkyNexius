"""SkyNexius apron management layer for BlueSky.

Owns the apron state machine (:class:`~skynnexius.apron.Apron`): stands, the
pushback queue and the ground service vehicles. Every completed pushback turns
into a taxi clearance and a radio call.

The apron layer is independent of the arrival sequencing layer of this version
of the project: it demonstrates ground handling next to the arrival stream.
"""
import sys
from pathlib import Path

# Repo root (the folder that holds the scripts/ package) for the imports below
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import bluesky as bs
from bluesky import core, stack
from bluesky.core.plugin import Plugin
from bluesky.network.publisher import state_publisher

from scripts.skynnexius import config as cfg
from scripts.skynnexius.apron import Apron
from scripts.skynnexius.config import (airport_position, offset_to_latlon,
                                       stand_position)

#: The layer instance, used by the portal.
apron_layer = None


def init_plugin():
    """BlueSky plugin initialisation."""
    global apron_layer
    apron_layer = ApronLayer()

    config = {
        'plugin_name': 'SKYNEXIUS_APRON',
        'plugin_type': 'sim',
    }
    return config


def _layer(plugin_name, attribute):
    plugin = Plugin.loaded_plugins.get(plugin_name)
    return getattr(plugin.imp, attribute, None) if plugin else None


def radio_layer():
    """Return the radio layer, if loaded."""
    return _layer('SKYNEXIUS_RADIO', 'radio_layer')


class ApronLayer(core.Entity):
    """Apron entity of the simulation node."""

    def __init__(self):
        super().__init__()
        self.apron = Apron()
        self.aptlat, self.aptlon = airport_position(bs.navdb)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def runway(self) -> str:
        """Active runway, taken from the weather layer when available."""
        weather = _layer('SKYNEXIUS_WEATHER', 'weather_layer')
        return weather.wx.runway if weather is not None else '18C'

    def _callsign(self) -> str:
        """First free SkyNexius callsign."""
        for index in range(1, 100):
            acid = f'SKY{index:02d}'
            if acid not in bs.traf.id:
                return acid
        return 'SKY99'

    # ------------------------------------------------------------------
    # BlueSky integration
    # ------------------------------------------------------------------
    @core.timed_function(name='skynexius_apron.update', dt=1.0)
    def update(self, dt):
        """Advance the apron timers and process the resulting events."""
        for event in self.apron.update(dt):
            self.handle_event(event)

    def handle_event(self, event: dict) -> None:
        """Translate an apron event into traffic and radio actions.

        The departure queue is not part of this version of the project: it is an
        arrival-sequencing baseline, so a pushback only produces a taxi
        clearance and a radio call.
        """
        kind = event['kind']
        acid = event.get('acid', '')
        stand = event.get('stand', '-')
        radio = radio_layer()
        runway = self.runway()
        runway_hdg = cfg.runways().get(runway, 226.0)

        if kind == 'pushback_approved':
            pushback_hdg = (runway_hdg + 180.0) % 360.0
            if radio is not None:
                radio.call('pushback_approved', acid=acid, hdg=pushback_hdg)
            # Visualise the manoeuvre by moving the aircraft off its stand
            if stand in self.apron.stands:
                offset = self.apron.stands[stand]
                lat, lon = offset_to_latlon(self.aptlat, self.aptlon,
                                            offset.north_nm + 0.05,
                                            offset.east_nm)
                bs.stack.stack(f'MOVE {acid} {lat:.5f} {lon:.5f} 0 '
                               f'{pushback_hdg:.0f} 8')

        elif kind == 'pushback_complete':
            if radio is not None:
                radio.call('taxi', acid=acid, stand=stand, rwy=runway)
            bs.stack.stack('TAXI ON', f'SPD {acid} 15',
                           f'HDG {acid} {runway_hdg:.0f}')

    @core.timed_function(name='skynexius_apron.reset', hook='reset')
    def reset(self):
        """Clear the apron when the simulation is reset."""
        self.apron = Apron()

    @state_publisher(topic='SKY_APRON', dt=1000)
    def publish(self):
        """Published apron state, consumed by the portal."""
        return self.apron.state()

    # ------------------------------------------------------------------
    # Stack commands
    # ------------------------------------------------------------------
    @stack.command(name='SPAWN')
    def spawn(self, stand: 'txt', actype: 'txt' = 'A320'):
        """SPAWN: create an aircraft on an apron stand (demo helper)."""
        stand = stand.upper()
        if stand not in self.apron.stands:
            return False, f'Unknown stand {stand}'
        if self.apron.stands[stand].occupant:
            return False, f'Stand {stand} is occupied'

        acid = self._callsign()
        lat, lon = stand_position(self.aptlat, self.aptlon, stand)
        before = bs.traf.ntraf
        bs.traf.cre(acid, actype.upper(), lat, lon,
                    cfg.runways().get(self.runway(), 184.0), 0.0, 0.0)
        if bs.traf.ntraf == before:
            return False, f'Could not create {acid}'
        self.apron.assign(acid, stand)
        bs.stack.stack('TAXI ON')
        return True, f'{acid} ({actype.upper()}) on stand {stand}'

    @stack.command(name='PUSHBACK')
    def pushback(self, acid: 'acid'):
        """PUSHBACK: request pushback clearance for an aircraft on a stand."""
        name = bs.traf.id[acid]
        try:
            requested = self.apron.request_pushback(name)
        except ValueError as error:
            return False, str(error)
        if not requested:
            return True, f'{name} is already in the pushback queue'
        radio = radio_layer()
        if radio is not None:
            radio.call('pushback', acid=name,
                       stand=self.apron.occupied_by.get(name, '-'))
        position = self.apron.pushback_queue().index(name) + 1
        return True, f'{name} pushback requested, position {position}'

    @stack.command(name='APPROVE')
    def approve(self, acid: 'acid'):
        """APPROVE: clear the pushback of an aircraft that requested it."""
        name = bs.traf.id[acid]
        if not self.apron.approve_pushback(name):
            return False, f'{name} has no pending pushback request'
        return True, f'{name} cleared for pushback'

    @stack.command(name='VEHICLE')
    def vehicle(self, kind: 'txt', stand: 'txt'):
        """VEHICLE: dispatch a service vehicle (TUG/FUEL/...) to a stand."""
        try:
            dispatched = self.apron.dispatch(kind.upper(), stand.upper())
        except ValueError as error:
            return False, str(error)
        return True, (f'{dispatched.vid} ({kind.upper()}) dispatched to '
                      f'{stand.upper()}')

    @stack.command(name='APRON')
    def report(self):
        """APRON: show the apron status."""
        state = self.apron.state()
        lines = [f'stands {state["occupied"]}/{len(self.apron.stands)} occupied, '
                 f'{len(self.apron.vehicles)} vehicles active']
        lines += [f'{name}: {stand.occupant} ({stand.status})'
                  for name, stand in self.apron.stands.items() if stand.occupant]
        if self.apron.queue:
            lines.append('pushback queue: ' + ', '.join(self.apron.queue))
        return True, '\n'.join(lines)