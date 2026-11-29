"""Airport description and every tunable of the engine.

Only real, sourced data is stored here for the airports. Two non-towered fields
are configured:

* N57 New Garden (Toughkenamon, PA): one runway 06/24, CTAF 123.05, no ground,
  tower or ATIS frequency. Threshold coordinates, true headings and the runway
  length are carried over from the previous version of this project (git
  history, see ``docs/ASSUMPTIONS.md``).
* KBTP Pittsburgh/Butler Regional (Butler, PA): one runway 08/26, CTAF 123.05.
  It is the field the published TrajAir dataset was recorded at, so it is the
  airport every real-data replay uses. Threshold coordinates, true headings,
  runway size and field elevation come from the FAA record (AirNav, effective
  26 Nov 2026).

Every numeric setting carries its unit in the name and a comment saying whether
it is a documented value, a dataset-derived value, or an engineering
placeholder that still has to be validated. Nothing here is operational.
"""

from __future__ import annotations

from dataclasses import dataclass, field

#: Airport used when none is configured.
DEFAULT_AIRPORT = 'N57'


@dataclass(frozen=True)
class AirportSpec:
    """A non-towered airport, one active runway, one CTAF."""

    code: str
    name: str
    lat_deg: float
    lon_deg: float
    elevation_ft: float
    ctaf_mhz: str
    runway: str
    threshold_lat_deg: float
    threshold_lon_deg: float
    runway_heading_deg: float
    runway_length_ft: float
    opposite_runway: str
    opposite_heading_deg: float


#: N57 New Garden Airport: 435.2 ft elevation, 3693 ft x 50 ft runway 06/24.
N57 = AirportSpec(
    code='N57',
    name='New Garden Airport, Toughkenamon PA',
    lat_deg=39.8305125,
    lon_deg=-75.7697536,
    elevation_ft=435.2,
    ctaf_mhz='123.050',
    runway='24',
    threshold_lat_deg=39.834051,
    threshold_lon_deg=-75.765046,
    runway_heading_deg=226.0,
    runway_length_ft=3693.0,
    opposite_runway='06',
    opposite_heading_deg=46.0,
)

#: KBTP Pittsburgh/Butler Regional Airport: 1248.4 ft elevation, 4801 ft x 100 ft
#: runway 08/26, CTAF 123.05. Threshold coordinates and true headings are the
#: FAA record. Runway 08 is the active runway because the TrajAir landings use
#: it: 19 of the 25 aircraft that descend below 1300 ft in the 2020-09-18 day
#: file roll out with a 69-73 degree track, against 2 on runway 26.
KBTP = AirportSpec(
    code='KBTP',
    name='Pittsburgh/Butler Regional Airport, Butler PA',
    lat_deg=40.7765833,
    lon_deg=-79.9510833,
    elevation_ft=1248.4,
    ctaf_mhz='123.050',
    runway='08',
    threshold_lat_deg=40.7745533,
    threshold_lon_deg=-79.9593283,
    runway_heading_deg=72.0,
    runway_length_ft=4801.0,
    opposite_runway='26',
    opposite_heading_deg=252.0,
)

#: Airports this build knows. Both entries are non-towered fields: the UI must
#: not offer a towered field (KPHL and its ground/tower/ATIS frequencies were
#: removed).
AIRPORTS: dict[str, AirportSpec] = {N57.code: N57, KBTP.code: KBTP}


def get_airport(code: str | None = None) -> AirportSpec:
    """Return an airport by code (default N57); unknown codes raise."""
    key = (code or DEFAULT_AIRPORT).upper()
    try:
        return AIRPORTS[key]
    except KeyError:
        raise KeyError(
            f'airport {key} is not configured; known: {sorted(AIRPORTS)}'
        ) from None


@dataclass(frozen=True)
class EngineSettings:
    """All tunables of the engine, with units.

    Values are engineering placeholders unless the comment says otherwise; they
    are copied into every saved run so a report can always state which settings
    produced it.
    """

    # --- fusion and uncertainty -------------------------------------------
    #: 1-sigma ADS-B position error [nm] (placeholder, validate against data).
    adsb_sigma_nm: float = 0.05
    #: ADS-B track is dropped after this long without an update [s].
    adsb_timeout_s: float = 10.0
    #: Radio-only ghost tracks expire after this long without a call [s].
    ghost_ttl_s: float = 45.0
    #: Initial 1-sigma position error of a ghost, per leg [nm]. A leg call only
    #: narrows the position to somewhere along that leg.
    ghost_sigma_nm: dict[str, float] = field(default_factory=lambda: {
        'ENTRY': 1.0, 'DOWNWIND': 0.8, 'BASE': 0.4, 'FINAL': 0.4,
        'UNKNOWN': 1.2,
    })
    #: Ghost uncertainty growth while the call is not refreshed [nm/s].
    ghost_sigma_growth_nm_s: float = 0.05
    #: Association gate between a radio call and an ADS-B track [sigma].
    fusion_gate_sigma: float = 2.0
    #: Hard cap on tracks handed to the order model (UI and CPU budget).
    max_tracks: int = 50
    #: Observations farther than this from the field are ignored [nm].
    track_radius_nm: float = 12.0

    # --- pattern geometry and speeds (AC 90-66C / C172S POH) --------------
    pattern_altitude_agl_ft: float = 1000.0
    pattern_offset_nm: float = 0.9
    pattern_downwind_nm: float = 1.4
    pattern_entry_nm: float = 1.5
    pattern_final_nm: float = 0.8
    pattern_speed_kt: float = 90.0
    final_speed_kt: float = 70.0
    slow_speed_kt: float = 65.0
    min_speed_kt: float = 40.0
    #: Nominal 3 degree glide path [ft per nm].
    glide_ft_per_nm: float = 318.0

    # --- leg classifier ----------------------------------------------------
    #: A new leg must be seen this many consecutive updates before it replaces
    #: the old one (hysteresis). The count is the only way to switch: a single
    #: confident sample is still a single sample.
    leg_confirm_updates: int = 2
    #: A candidate below this confidence is not even counted towards a switch.
    leg_confirm_confidence: float = 0.5

    # --- time-to-threshold prediction -------------------------------------
    #: 1-sigma ground-speed forecast error [kt] (placeholder).
    speed_sigma_kt: float = 6.0
    #: Relative path/leg-assumption error of the physics ETA (placeholder).
    eta_bias: float = 0.05
    #: Floor of the ETA standard deviation [s] (placeholder).
    eta_floor_s: float = 4.0
    #: ETA sigma grows with distance from the field [s per nm] (placeholder).
    eta_distance_sigma_s_per_nm: float = 1.5
    #: On final, assume the aircraft decelerates from its current ground speed
    #: to the approach speed over the remaining path, instead of keeping the
    #: current speed. Constant-deceleration average speed: 2*path/(v+v_final).
    #: Disable only to reproduce the earlier constant-speed results.
    model_final_deceleration: bool = True

    # --- order -------------------------------------------------------------
    #: Monte-Carlo draws used to turn ETA distributions into rank probabilities.
    mc_draws: int = 2000
    #: Aircraft considered by the order model at once.
    max_order_aircraft: int = 20

    # --- breakdown detector ------------------------------------------------
    #: Required spacing at the threshold [s] (project placeholder).
    min_gap_s: float = 60.0
    #: A warning fires this much before the spacing is actually violated [s].
    warn_margin_s: float = 15.0
    #: Runway occupancy after a landing [s] (project placeholder).
    runway_occupancy_s: float = 35.0
    #: Below this probability an adjacent pair is reported as unstable.
    order_probability_min: float = 0.75
    #: Consecutive updates needed to raise / clear an alert (hysteresis).
    escalate_updates: int = 2
    deescalate_updates: int = 10
    #: A warning is not re-raised within this window [s].
    warning_cooldown_s: float = 30.0

    # --- landing detection (observation-derived, never ground truth) -------
    landing_radius_nm: float = 0.25
    landing_height_ft: float = 400.0
    #: A callsign is not counted as landing twice inside this window [s]. One
    #: circuit is about three minutes, so 300 s cannot suppress a real second
    #: arrival of the same aircraft, but it does stop the engine counting the
    #: same touch-and-go on every 1 Hz update while the aircraft rolls out.
    landing_dedup_s: float = 300.0

    # --- evaluation truth (used ONLY for scoring after a run) --------------
    truth_radius_nm: float = 1.0
    truth_height_ft: float = 200.0

    # --- advisory text -----------------------------------------------------
    #: Aircraft that receive an order advisory each update.
    advisory_limit: int = 4
