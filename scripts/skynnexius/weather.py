"""Weather and environment layer.

The :class:`Weather` model keeps track of the meteorological conditions at the
airport, derives operational consequences from them (active runway, headwind
and crosswind components, flight category, low-visibility procedures) and
formats a METAR for the radio layer and the portal.

The class is deliberately free of BlueSky imports: the weather *plugin* applies
the model to BlueSky's wind field and publishes its state to the portal.
"""

from __future__ import annotations

import math
from datetime import datetime, timezone

from . import config as cfg

#: Visibility below which low-visibility procedures start [m].
LVP_VISIBILITY = 600.0

#: Flight category thresholds (visibility [m], ceiling [ft]).
_FLIGHT_CATEGORY_LIMITS = {
    'LIFR': (1600.0, 500.0),
    'IFR': (4800.0, 1000.0),
    'MVFR': (8000.0, 3000.0),
}


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


class Weather:
    """Weather and environment state for one airport.

    Arguments:
    - airport: ICAO code used in the METAR and radio calls
    - runways: mapping of runway designator to true heading [deg]
    """

    def __init__(self, airport: str | None = None,
                 runways: dict[str, float] | None = None) -> None:
        self.airport = (airport or cfg.airport()).upper()
        self.runways = dict(runways if runways is not None
                            else cfg.runways(self.airport))

        # Default conditions: a typical Dutch autumn afternoon
        self.wind_dir = 270.0       # [deg], direction the wind comes *from*
        self.wind_speed = 12.0      # [kt]
        self.wind_gust = 0.0        # [kt]
        self.visibility = 9999.0    # [m]
        self.ceiling = 3500.0       # [ft]
        self.temperature = 12.0     # [deg C]
        self.humidity = 70.0        # [%]
        self.qnh = 1013.0           # [hPa]
        self.runway = self.runway_in_use()

    # ------------------------------------------------------------------
    # Setters (values are clamped to realistic ranges)
    # ------------------------------------------------------------------
    def set_wind(self, direction: float, speed: float, gust: float = 0.0) -> str:
        """Set wind direction and speed, with an optional gust value."""
        self.wind_dir = _clamp(float(direction), 0.0, 359.0)
        self.wind_speed = _clamp(float(speed), 0.0, 99.0)
        self.wind_gust = _clamp(float(gust), 0.0, 99.0)
        if self.wind_gust < self.wind_speed:
            self.wind_gust = 0.0        # a gust below the mean wind is meaningless
        self.runway = self.runway_in_use()
        return f'wind {self.wind_dir:03.0f}/{self.wind_speed:.0f} kt' + \
               (f' gusting {self.wind_gust:.0f} kt' if self.wind_gust else '')

    def set_visibility(self, meters: float) -> str:
        """Set the prevailing visibility [m]."""
        self.visibility = _clamp(float(meters), 50.0, 9999.0)
        return f'visibility {self.visibility:.0f} m'

    def set_ceiling(self, feet: float) -> str:
        """Set the cloud ceiling [ft] (0 means no ceiling)."""
        self.ceiling = _clamp(float(feet), 0.0, 25000.0)
        return f'ceiling {self.ceiling:.0f} ft'

    def set_qnh(self, hpa: float) -> str:
        """Set the altimeter setting [hPa]."""
        self.qnh = _clamp(float(hpa), 950.0, 1050.0)
        return f'QNH {self.qnh:.0f} hPa'

    def set_temperature(self, celsius: float) -> str:
        """Set the outside air temperature [deg C]."""
        self.temperature = _clamp(float(celsius), -40.0, 50.0)
        return f'temperature {self.temperature:.0f} C'

    # ------------------------------------------------------------------
    # Derived operational values
    # ------------------------------------------------------------------
    def headwind(self, runway: str) -> float:
        """Headwind component on a runway [kt] (negative is tailwind)."""
        return self.wind_speed * math.cos(
            math.radians(self.wind_dir - self.runways[runway]))

    def crosswind(self, runway: str) -> float:
        """Crosswind component on a runway [kt] (always positive)."""
        return abs(self.wind_speed * math.sin(
            math.radians(self.wind_dir - self.runways[runway])))

    def runway_in_use(self) -> str:
        """The runway with the largest headwind component."""
        return max(self.runways, key=self.headwind)

    def flight_category(self) -> str:
        """VFR / MVFR / IFR / LIFR based on visibility and ceiling."""
        for category, (vis, ceiling) in _FLIGHT_CATEGORY_LIMITS.items():
            if self.visibility < vis or (0.0 < self.ceiling < ceiling):
                return category
        return 'VFR'

    def lvp_active(self) -> bool:
        """True when low-visibility procedures are in force."""
        return self.visibility < LVP_VISIBILITY

    def wind_limiting(self, crosswind_limit: float = 25.0) -> bool:
        """True when the crosswind on the active runway exceeds a limit."""
        return self.crosswind(self.runway) > crosswind_limit

    def dewpoint(self) -> float:
        """Approximate dewpoint [deg C] from temperature and humidity."""
        return self.temperature - (100.0 - self.humidity) / 5.0

    # ------------------------------------------------------------------
    # METAR
    # ------------------------------------------------------------------
    def _wind_group(self) -> str:
        if self.wind_speed < 0.5:
            return '00000KT'
        group = f'{self.wind_dir:03.0f}{self.wind_speed:02.0f}'
        if self.wind_gust:
            group += f'G{self.wind_gust:02.0f}'
        return group + 'KT'

    def _visibility_group(self) -> str:
        return '9999' if self.visibility >= 9999.0 else f'{self.visibility:04.0f}'

    def _cloud_group(self) -> str:
        if self.ceiling <= 0.0:
            return 'NSC'
        if self.ceiling >= 5000.0:
            return 'SCT050'
        return f'BKN{self.ceiling / 100.0:03.0f}'

    def metar(self, now: datetime | None = None) -> str:
        """Return the current conditions as a METAR string."""
        now = now or datetime.now(timezone.utc)
        temperature = int(round(self.temperature))
        dewpoint = int(round(self.dewpoint()))
        dewpoint_group = f'M{abs(dewpoint):02d}' if dewpoint < 0 else f'{dewpoint:02d}'
        return (f'{self.airport} {now:%d%H%M}Z {self._wind_group()} '
                f'{self._visibility_group()} {self._cloud_group()} '
                f'{temperature:02d}/{dewpoint_group} '
                f'Q{self.qnh:04.0f} NOSIG')

    def summary(self) -> str:
        """One-line operational summary for the portal and console."""
        return (f'{self.metar()} | rwy {self.runway} in use '
                f'(headwind {self.headwind(self.runway):.0f} kt, '
                f'crosswind {self.crosswind(self.runway):.0f} kt) | '
                f'{self.flight_category()}')

    # ------------------------------------------------------------------
    # Serialisation
    # ------------------------------------------------------------------
    def state(self) -> dict:
        """State dictionary published to clients."""
        return {
            'airport': self.airport,
            'metar': self.metar(),
            'wind_dir': round(self.wind_dir, 0),
            'wind_speed': round(self.wind_speed, 0),
            'wind_gust': round(self.wind_gust, 0),
            'visibility': round(self.visibility, 0),
            'ceiling': round(self.ceiling, 0),
            'temperature': round(self.temperature, 1),
            'dewpoint': round(self.dewpoint(), 1),
            'qnh': round(self.qnh, 0),
            'runway': self.runway,
            'headwind': round(self.headwind(self.runway), 1),
            'crosswind': round(self.crosswind(self.runway), 1),
            'category': self.flight_category(),
            'lvp': self.lvp_active(),
            'wind_limiting': self.wind_limiting(),
        }
