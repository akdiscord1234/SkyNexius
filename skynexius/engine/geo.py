"""Small-distance geometry helpers used by every engine stage.

The airport is small (a few nautical miles), so a local flat-earth frame is
accurate to well under a metre and much easier to reason about than ECEF maths.
Functions take and return nautical miles in that frame unless the name says
``_deg``.
"""

from __future__ import annotations

import math

#: Mean earth radius [nm]. 3440.065 nm = 6371.0088 km.
EARTH_RADIUS_NM = 3440.065

#: One degree of latitude in nautical miles (by definition of the nm).
NM_PER_DEG_LAT = 60.0


def wrap360(angle_deg: float) -> float:
    """Wrap an angle to [0, 360) degrees."""
    return angle_deg % 360.0


def wrap180(angle_deg: float) -> float:
    """Wrap an angle difference to (-180, 180] degrees."""
    wrapped = (angle_deg + 180.0) % 360.0 - 180.0
    return 180.0 if wrapped == -180.0 else wrapped


def distance_nm(lat1_deg: float, lon1_deg: float,
                lat2_deg: float, lon2_deg: float) -> float:
    """Great-circle distance between two positions [nm] (haversine)."""
    dlat = math.radians(lat2_deg - lat1_deg)
    dlon = math.radians(lon2_deg - lon1_deg)
    a = (math.sin(dlat / 2.0) ** 2
         + math.cos(math.radians(lat1_deg))
         * math.cos(math.radians(lat2_deg))
         * math.sin(dlon / 2.0) ** 2)
    return 2.0 * EARTH_RADIUS_NM * math.asin(min(1.0, math.sqrt(a)))


def bearing_deg(lat1_deg: float, lon1_deg: float,
                lat2_deg: float, lon2_deg: float) -> float:
    """Initial true bearing from point 1 to point 2 [deg]."""
    phi1 = math.radians(lat1_deg)
    phi2 = math.radians(lat2_deg)
    dlambda = math.radians(lon2_deg - lon1_deg)
    y = math.sin(dlambda) * math.cos(phi2)
    x = (math.cos(phi1) * math.sin(phi2)
         - math.sin(phi1) * math.cos(phi2) * math.cos(dlambda))
    return wrap360(math.degrees(math.atan2(y, x)))


def offset_nm(origin_lat_deg: float, origin_lon_deg: float,
              lat_deg: float, lon_deg: float) -> tuple[float, float]:
    """Convert a position to a (north_nm, east_nm) offset from an origin."""
    north_nm = (lat_deg - origin_lat_deg) * NM_PER_DEG_LAT
    cos_lat = math.cos(math.radians(origin_lat_deg))
    east_nm = (lon_deg - origin_lon_deg) * NM_PER_DEG_LAT * cos_lat
    return north_nm, east_nm


def latlon_from_offset(origin_lat_deg: float, origin_lon_deg: float,
                       north_nm: float, east_nm: float) -> tuple[float, float]:
    """Convert a (north_nm, east_nm) offset back to a position [deg]."""
    lat_deg = origin_lat_deg + north_nm / NM_PER_DEG_LAT
    cos_lat = max(math.cos(math.radians(origin_lat_deg)), 1e-6)
    lon_deg = origin_lon_deg + east_nm / (NM_PER_DEG_LAT * cos_lat)
    return lat_deg, lon_deg


def unit_vector(heading_deg: float) -> tuple[float, float]:
    """Unit vector (north, east) pointing along a true heading."""
    radians = math.radians(heading_deg)
    return math.cos(radians), math.sin(radians)


def heading_of(north: float, east: float) -> float:
    """True heading [deg] of a (north, east) vector."""
    return wrap360(math.degrees(math.atan2(east, north)))


def dot(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Dot product of two (north, east) vectors."""
    return a[0] * b[0] + a[1] * b[1]


def distance_point_to_segment_nm(point: tuple[float, float],
                                 start: tuple[float, float],
                                 end: tuple[float, float]) -> float:
    """Distance from a point to a segment in the local (north, east) frame [nm]."""
    sx, sy = start
    ex, ey = end
    px, py = point
    dx, dy = ex - sx, ey - sy
    length_sq = dx * dx + dy * dy
    if length_sq <= 1e-12:
        return math.hypot(px - sx, py - sy)
    t = ((px - sx) * dx + (py - sy) * dy) / length_sq
    t = min(1.0, max(0.0, t))
    return math.hypot(px - (sx + t * dx), py - (sy + t * dy))


def path_length_nm(point: tuple[float, float],
                   waypoints: list[tuple[float, float]]) -> float:
    """Distance along a path from ``point`` through ``waypoints`` [nm]."""
    total = 0.0
    current = point
    for waypoint in waypoints:
        total += math.hypot(waypoint[0] - current[0], waypoint[1] - current[1])
        current = waypoint
    return total
