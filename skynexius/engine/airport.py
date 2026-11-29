"""Runway frame and standard left-hand pattern geometry.

The threshold is the origin, ``u`` points along the landing direction and
``left`` points to the pattern side (runway heading minus 90 degrees). With
``u`` and ``left`` as (north, east) unit vectors:

    abeam          = left * offset                  (downwind -> base turn)
    downwind_start = abeam + u * downwind           (beyond the departure end)
    entry_join     = downwind_start + u * entry     (45 degree entry point)
    final_fix      = -u * final                     (base -> final turn)
    threshold      = origin

All distances are nautical miles, altitudes feet, headings degrees true.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from . import config as cfg
from . import geo
from .types import BASE, DEPARTURE, DOWNWIND, ENTRY, FINAL

Point = tuple[float, float]


@dataclass(frozen=True)
class PatternGeometry:
    """Geometry of one runway and its pattern, in the local (north, east) frame."""

    airport: cfg.AirportSpec
    settings: cfg.EngineSettings

    @property
    def threshold_lat_deg(self) -> float:
        return self.airport.threshold_lat_deg

    @property
    def threshold_lon_deg(self) -> float:
        return self.airport.threshold_lon_deg

    @property
    def heading_deg(self) -> float:
        return self.airport.runway_heading_deg

    @property
    def elevation_ft(self) -> float:
        return self.airport.elevation_ft

    @property
    def pattern_alt_ft(self) -> float:
        """Pattern altitude above mean sea level [ft]."""
        return self.elevation_ft + self.settings.pattern_altitude_agl_ft

    # --- vectors and points ------------------------------------------------
    @property
    def u(self) -> Point:
        """Unit vector along the landing direction (north, east)."""
        return geo.unit_vector(self.heading_deg)

    @property
    def left(self) -> Point:
        """Unit vector to the pattern side (left of the landing direction)."""
        return geo.unit_vector(self.heading_deg - 90.0)

    @property
    def abeam(self) -> Point:
        """Abeam the threshold, on the downwind centreline [nm]."""
        left = self.left
        return (left[0] * self.settings.pattern_offset_nm,
                left[1] * self.settings.pattern_offset_nm)

    @property
    def downwind_start(self) -> Point:
        """Start of the downwind leg, beyond the departure end [nm]."""
        u = self.u
        abeam = self.abeam
        return (abeam[0] + u[0] * self.settings.pattern_downwind_nm,
                abeam[1] + u[1] * self.settings.pattern_downwind_nm)

    @property
    def entry_join(self) -> Point:
        """45 degree entry point [nm]."""
        u = self.u
        start = self.downwind_start
        return (start[0] + u[0] * self.settings.pattern_entry_nm,
                start[1] + u[1] * self.settings.pattern_entry_nm)

    @property
    def final_fix(self) -> Point:
        """Base-to-final turn point, before the threshold [nm]."""
        u = self.u
        return (-u[0] * self.settings.pattern_final_nm,
                -u[1] * self.settings.pattern_final_nm)

    @property
    def threshold(self) -> Point:
        """The runway threshold (the origin of the frame)."""
        return (0.0, 0.0)

    # --- conversions -------------------------------------------------------
    def offset(self, lat_deg: float, lon_deg: float) -> Point:
        """(north_nm, east_nm) of a position relative to the threshold."""
        return geo.offset_nm(self.threshold_lat_deg, self.threshold_lon_deg,
                             lat_deg, lon_deg)

    def to_latlon(self, point: Point) -> tuple[float, float]:
        """(lat_deg, lon_deg) of a local-frame point."""
        return geo.latlon_from_offset(self.threshold_lat_deg,
                                      self.threshold_lon_deg,
                                      point[0], point[1])

    def along_lateral(self, lat_deg: float, lon_deg: float) -> tuple[float, float]:
        """(along_nm, lateral_nm): along the landing direction, toward pattern side."""
        point = self.offset(lat_deg, lon_deg)
        return geo.dot(point, self.u), geo.dot(point, self.left)

    def distance_to_threshold_nm(self, lat_deg: float, lon_deg: float) -> float:
        """Straight-line distance to the threshold [nm]."""
        point = self.offset(lat_deg, lon_deg)
        return math.hypot(point[0], point[1])

    def altitude_agl_ft(self, alt_ft: float) -> float:
        """Height above the field [ft]."""
        return alt_ft - self.elevation_ft

    def glide_altitude_ft(self, distance_nm: float) -> float:
        """Height on the nominal glide path, capped at pattern altitude [ft MSL]."""
        return min(self.pattern_alt_ft,
                   max(self.elevation_ft + 50.0,
                       distance_nm * self.settings.glide_ft_per_nm))

    # --- path and speeds ---------------------------------------------------
    def leg_paths(self) -> dict[str, tuple[Point, Point]]:
        """Start/end points of the airborne legs (entry, downwind, base, final)."""
        return {
            ENTRY: (self.entry_join, self.downwind_start),
            DOWNWIND: (self.downwind_start, self.abeam),
            BASE: (self.abeam, self.final_fix),
            FINAL: (self.final_fix, self.threshold),
        }

    def waypoints_from(self, leg: str, point: Point) -> list[Point] | None:
        """Waypoints from ``point`` to the threshold along a leg's route.

        ``None`` means the aircraft has no predicted threshold time: it is
        departing. Unknown traffic is assumed to be inbound straight to the
        threshold, which is the weakest assumption and is documented as such.
        """
        if leg == DEPARTURE:
            return None
        if leg == FINAL:
            return [self.threshold]
        if leg == BASE:
            return [self.final_fix, self.threshold]
        if leg == DOWNWIND:
            return [self.abeam, self.final_fix, self.threshold]
        if leg == ENTRY:
            return [self.downwind_start, self.abeam, self.final_fix,
                    self.threshold]
        return [self.threshold]        # UNKNOWN: straight-in

    def leg_speed_kt(self, leg: str) -> float:
        """Nominal ground speed of a leg [kt], used when a track has no speed."""
        if leg == FINAL:
            return self.settings.final_speed_kt
        if leg in (BASE, DOWNWIND, ENTRY):
            return self.settings.pattern_speed_kt
        return self.settings.pattern_speed_kt


def default_geometry(settings: cfg.EngineSettings | None = None,
                     airport: cfg.AirportSpec | None = None) -> PatternGeometry:
    """Pattern geometry of the configured airport (N57 by default)."""
    return PatternGeometry(airport or cfg.get_airport(), settings
                           or cfg.EngineSettings())
