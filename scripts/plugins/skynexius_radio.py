"""SkyNexius radio layer for BlueSky.

Wraps :class:`~skynnexius.radio.Radio` in a simulation entity: it records the
voice traffic around the airport, offers the ``CTAF`` and ``ATIS`` stack
commands, and publishes the transcript on the ``SKY_RADIO`` topic for the
portal. Other layers use :meth:`RadioLayer.call` to generate their calls.
"""
import sys
from pathlib import Path

# Repo root (the folder that holds the scripts/ package) for the imports below
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from bluesky import core, stack
from bluesky.core.plugin import Plugin
from bluesky.network.publisher import state_publisher

from scripts.skynnexius import config as cfg
from scripts.skynnexius.radio import Radio
from scripts.skynnexius.unicom import AdvisoryService, TrafficItem

#: The layer instance, so other plugins can transmit on the frequency.
radio_layer = None


def init_plugin():
    """BlueSky plugin initialisation."""
    global radio_layer
    radio_layer = RadioLayer()

    config = {
        'plugin_name': 'SKYNEXIUS_RADIO',
        'plugin_type': 'sim',
    }
    return config


def weather_layer():
    """Return the weather layer, if the weather plugin is loaded."""
    plugin = Plugin.loaded_plugins.get('SKYNEXIUS_WEATHER')
    return getattr(plugin.imp, 'weather_layer', None) if plugin else None


def sequencing_layer():
    """Return the sequencing layer, if the sequencing plugin is loaded."""
    plugin = Plugin.loaded_plugins.get('SKYNEXIUS_SEQUENCING')
    return getattr(plugin.imp, 'sequencing_layer', None) if plugin else None


class RadioLayer(core.Entity):
    """Radio and phraseology entity of the simulation node."""

    def __init__(self):
        super().__init__()
        self.radio = Radio()
        #: The automated UNICOM: one request, one brief informational reply.
        self.unicom = AdvisoryService(enabled=cfg.UNICOM_ENABLED)

    # ------------------------------------------------------------------
    # Interface used by the other layers
    # ------------------------------------------------------------------
    def call(self, calltype: str, **kwargs):
        """Transmit one of the standard calls (see ``radio._PHRASES``)."""
        return self.radio.call(calltype, **kwargs)

    def transmit(self, sender: str, text: str, channel: str = 'CTAF'):
        """Record a free-text transmission."""
        return self.radio.transmit(sender, text, channel)

    def atis_letter(self) -> str:
        """Current ATIS information letter."""
        return self.radio.atis_letter()

    # ------------------------------------------------------------------
    # BlueSky integration
    # ------------------------------------------------------------------
    @core.timed_function(name='skynexius_radio.reset', hook='reset')
    def reset(self):
        """Clear the transcript when the simulation is reset."""
        self.radio.clear()
        enabled = self.unicom.enabled
        self.unicom = AdvisoryService(enabled=enabled)

    @state_publisher(topic='SKY_RADIO', dt=1000)
    def publish(self):
        """Published transcript and automated-advisory state, for the portal."""
        state = self.radio.state()
        state['unicom'] = self.unicom.describe()
        return state

    # ------------------------------------------------------------------
    # Automated UNICOM advisory
    # ------------------------------------------------------------------
    def _traffic_snapshot(self) -> list[TrafficItem]:
        """The traffic the automated advisory may report, from the sequencer."""
        layer = sequencing_layer()
        seq = getattr(layer, 'seq', None) if layer is not None else None
        if seq is None:
            return []

        items: list[TrafficItem] = []
        state = seq.state(float(bs.sim.simt))
        # The pilot model publishes the pattern; the FCFS model the queue.
        for entry in state.get('pattern', []):
            items.append(TrafficItem(entry.get('acid', ''),
                                     entry.get('type', ''),
                                     entry.get('leg', ''),
                                     entry.get('distance_nm')))
        if not items:
            for arrival in getattr(seq, 'queue', []):
                acid = getattr(arrival, 'acid', '')
                try:
                    actype = bs.traf.type[bs.traf.id.index(acid)]
                except (ValueError, AttributeError):
                    actype = ''
                items.append(TrafficItem(acid, actype,
                                         getattr(arrival, 'state', ''),
                                         getattr(arrival, 'distance_nm', None)))
        # Traffic closest to the runway first: that is the useful order.
        items.sort(key=lambda item: (item.distance_nm is None,
                                     item.distance_nm or 0.0))
        return items

    # ------------------------------------------------------------------
    # Stack commands
    # ------------------------------------------------------------------
    @stack.command(name='CTAF')
    def ctaf(self, text: 'string'):
        """CTAF: transmit a message on a radio frequency.

            Arguments:
            - text: '<message>', or '<CHANNEL> <message>' where CHANNEL is one
              of GND, TWR, CTAF or ATIS
        """
        text = text.strip()
        if not text:
            return False, 'Usage: CTAF [GND|TWR|CTAF|ATIS] <message>'

        channel = 'CTAF'
        head, _, tail = text.partition(' ')
        if head.upper() in self.radio.frequencies and tail:
            channel, text = head.upper(), tail

        transmission = self.radio.transmit('ATC', text, channel)
        return True, transmission.line()

    @stack.command(name='ATIS')
    def atis(self):
        """ATIS: broadcast the current automatic terminal information."""
        weather = weather_layer()
        if weather is not None:
            self.radio.call('atis', wind=weather.wx.wind_dir,
                            speed=weather.wx.wind_speed,
                            vis=weather.wx.visibility,
                            rwy=weather.wx.runway)
        else:
            self.radio.call('atis')
        return True, self.radio.log[-1].line()

    @stack.command(name='RADIO')
    def report(self):
        """RADIO: show the radio status and the last transmissions."""
        lines = [f'channel {name}: {freq} MHz'
                 for name, freq in self.radio.frequencies.items()]
        lines.insert(0, f'{self.radio.state()["count"]} transmissions, '
                        f'ATIS information {self.radio.atis_letter()}')
        lines += [tx.line() for tx in list(self.radio.log)[-5:]]
        return True, '\n'.join(lines)

    @stack.command(name='UNICOM')
    def unicom_cmd(self, action: 'txt' = ''):
        """UNICOM: the automated advisory on the CTAF.

        One request, one brief informational reply (47 CFR 87.219, 87.213(c)).
        The trigger is a deliberate request, not the word "advisory", so normal
        calls such as "traffic advisory" cannot set it off by accident.

            Arguments:
            - action: ON, OFF, REQUEST, or nothing for the status
        """
        action = action.strip().upper()
        if action in ('ON', 'OFF'):
            enabled = self.unicom.set_enabled(action == 'ON')
            cfg.UNICOM_ENABLED = enabled
            return True, (f'automated UNICOM advisory '
                          f"{'enabled' if enabled else 'disabled'}")
        if action == 'REQUEST':
            weather = weather_layer()
            runway = weather.wx.runway if weather is not None else cfg.default_runway()
            broadcast = self.unicom.request(float(bs.sim.simt),
                                           self._traffic_snapshot(),
                                           cfg.airport(), runway)
            if broadcast is None:
                if not self.unicom.enabled:
                    return False, ('automated UNICOM advisory is off '
                                   '(MODE ADVISORY or UNICOM ON)')
                return False, ('automated UNICOM advisory is rate limited '
                               f'({self.unicom.rate_limit_s:.0f} s)')
            # It is a real transmission on the CTAF, so it belongs in the log.
            self.radio.transmit('UNICOM', broadcast.text, 'CTAF')
            return True, broadcast.text
        described = self.unicom.describe()
        last = described.get('last')
        lines = [f"automated UNICOM advisory "
                 f"{'on' if described['enabled'] else 'off'}, "
                 f"{described['replies']} replies, "
                 f"{described['refused']} refused"]
        if last:
            lines.append(f"last: {last['text']}")
            lines.append(f"compliance: {'ok' if last['ok'] else 'FAILED'} "
                         f"({last['words']} words, {last['seconds']} s)")
        return True, '\n'.join(lines)
