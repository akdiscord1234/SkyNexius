"""SkyNexius weather and environment layer for BlueSky.

The plugin creates the :class:`~skynnexius.weather.Weather` model inside the
simulation node, keeps BlueSky's wind field in sync with it, exposes it through
the ``WX`` stack command and publishes its state on the ``SKY_WX`` topic so the
PyQt6 portal can display and control it.
"""
import sys
from pathlib import Path

# Repo root (the folder that holds the scripts/ package) for the imports below
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import bluesky as bs
from bluesky import core, stack
from bluesky.core.plugin import Plugin
from bluesky.network.publisher import state_publisher
from bluesky.tools.aero import kts

from scripts.skynnexius.config import airport_position
from scripts.skynnexius.weather import Weather

#: The layer instance, so other plugins (radio, FCFS) can query the weather.
weather_layer = None


def init_plugin():
    """BlueSky plugin initialisation."""
    global weather_layer
    weather_layer = WeatherLayer()

    config = {
        'plugin_name': 'SKYNEXIUS_WEATHER',
        'plugin_type': 'sim',
    }
    return config


def radio_layer():
    """Return the radio layer of the radio plugin, if it is loaded."""
    plugin = Plugin.loaded_plugins.get('SKYNEXIUS_RADIO')
    return getattr(plugin.imp, 'radio_layer', None) if plugin else None


class WeatherLayer(core.Entity):
    """Weather and environment entity of the simulation node."""

    def __init__(self):
        super().__init__()
        self.wx = Weather()
        self.aptlat, self.aptlon = airport_position(bs.navdb)
        self.apply_wind()

    # ------------------------------------------------------------------
    # BlueSky integration
    # ------------------------------------------------------------------
    @core.timed_function(name='skynexius_weather.wind', dt=5.0)
    def apply_wind(self):
        """Keep BlueSky's wind field equal to the weather model."""
        bs.traf.wind.clear()
        bs.traf.wind.addpoint(self.aptlat, self.aptlon,
                              self.wx.wind_dir, self.wx.wind_speed * kts)

    @core.timed_function(name='skynexius_weather.reset', hook='reset')
    def reset(self):
        """Restore the default conditions when the simulation is reset."""
        self.wx = Weather()
        self.apply_wind()

    @state_publisher(topic='SKY_WX', dt=2000)
    def publish(self):
        """Published weather state, consumed by the portal."""
        return self.wx.state()

    def announce_atis(self):
        """Read the current ATIS information on the ATIS frequency."""
        radio = radio_layer()
        if radio is None:
            return True, 'ATIS unavailable (radio layer not loaded)'
        radio.call('atis', wind=self.wx.wind_dir, speed=self.wx.wind_speed,
                   vis=self.wx.visibility, rwy=self.wx.runway)
        return True, f'ATIS information {radio.atis_letter()}'

    # ------------------------------------------------------------------
    # Stack command
    # ------------------------------------------------------------------
    @stack.command(name='WX')
    def wxcmd(self, args: 'string' = ''):
        """WX: show or change the weather.

            Arguments:
            - args: REPORT (default), WIND dir spd [gust], VIS meters,
              CEIL feet, QNH hpa, TEMP celsius, or METAR
        """
        parts = args.split()
        if not parts or parts[0].lower() in ('report', 'show'):
            return True, self.wx.summary()

        keyword = parts[0].lower()
        try:
            values = [float(value) for value in parts[1:]]
        except ValueError:
            return False, 'WX: numeric arguments expected'

        if keyword == 'metar':
            return True, self.wx.metar()
        if keyword == 'wind' and len(values) >= 2:
            message = self.wx.set_wind(values[0], values[1],
                                       values[2] if len(values) > 2 else 0.0)
            self.apply_wind()
            self.announce_atis()
            return True, message
        if keyword in ('vis', 'visibility') and values:
            return True, self.wx.set_visibility(values[0])
        if keyword in ('ceil', 'ceiling') and values:
            return True, self.wx.set_ceiling(values[0])
        if keyword == 'qnh' and values:
            return True, self.wx.set_qnh(values[0])
        if keyword in ('temp', 'temperature') and values:
            return True, self.wx.set_temperature(values[0])
        return False, ('Usage: WX [REPORT|METAR|WIND dir spd [gust]|'
                       'VIS m|CEIL ft|QNH hpa|TEMP c]')
