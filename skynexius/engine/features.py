"""Operational-only feature vector for the ML ETA model.

Every value here is computable at decision time from a track and the runway
geometry: distance, path length, speed, height, heading error, lateral offset,
vertical speed, uncertainty and the classified leg. There is no landing time,
no frame index and no truth in this vector.
"""

from __future__ import annotations

from . import geo
from .airport import PatternGeometry
from .types import BASE, DOWNWIND, ENTRY, FINAL, Track

#: Feature order is part of the model artifact contract.
FEATURE_NAMES = (
    'distance_nm', 'path_nm', 'gs_kt', 'alt_agl_ft',
    'height_above_glide_ft', 'heading_error_deg', 'lateral_offset_nm',
    'vs_fpm', 'sigma_nm', 'is_ghost',
    'leg_entry', 'leg_downwind', 'leg_base', 'leg_final',
)


def build_features(track: Track, geometry: PatternGeometry) -> list[float]:
    """Feature vector, in :data:`FEATURE_NAMES` order."""
    point = geometry.offset(track.lat_deg, track.lon_deg)
    waypoints = geometry.waypoints_from(track.leg, point)
    path_nm = geo.path_length_nm(point, waypoints) if waypoints else 0.0
    distance_nm = geometry.distance_to_threshold_nm(track.lat_deg,
                                                    track.lon_deg)
    agl_ft = geometry.altitude_agl_ft(track.alt_ft)
    glide_agl_ft = (geometry.glide_altitude_ft(distance_nm)
                    - geometry.elevation_ft)
    _, lateral_nm = geometry.along_lateral(track.lat_deg, track.lon_deg)
    heading_error = abs(geo.wrap180(track.trk_deg - geometry.heading_deg))
    leg_flags = [1.0 if track.leg == leg else 0.0
                 for leg in (ENTRY, DOWNWIND, BASE, FINAL)]
    return [
        distance_nm, path_nm, track.gs_kt, agl_ft,
        agl_ft - glide_agl_ft, heading_error, lateral_nm,
        track.vs_fpm, track.sigma_nm, 1.0 if track.is_ghost else 0.0,
        *leg_flags,
    ]
