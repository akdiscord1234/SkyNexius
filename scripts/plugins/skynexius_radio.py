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

from scripts.skynnexius.radio import Radio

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


class RadioLayer(core.Entity):
    """Radio and phraseology entity of the simulation node."""

    def __init__(self):
        super().__init__()
        self.radio = Radio()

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

    @state_publisher(topic='SKY_RADIO', dt=1000)
    def publish(self):
        """Published transcript, consumed by the portal."""
        return self.radio.state()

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
