"""VFR traffic-pattern model: pilots sequencing themselves, no tower.

At a non-towered field nobody assigns a sequence, issues clearances or applies
radar separation. Each pilot flies the standard pattern (45 degree entry,
downwind, base, final at pattern altitude), announces on the CTAF, watches the
aircraft ahead (ADS-B / see-and-avoid) and decides to continue, extend the
downwind, fly a 360 for spacing, or go around. The only hard constraint is the
runway itself: it must be clear before touching down (AIM 4-3, 14 CFR 91.113).

The geometry, with the threshold at the origin, ``u`` the landing direction and
``l`` the left normal:

    downwind start = l*offset + u*downwind     (beyond the departure end)
    abeam          = l*offset                  (downwind -> base turn)
    final fix      = -u*final                  (base -> final turn)
    threshold      = origin

Everything is left-hand traffic at pattern altitude. The module is free of
BlueSky imports and can be tested on its own.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from . import config as cfg
from .advisor import CONFLICT, Advisory, Advisor
from .fcfs import ArrivalSequencer
from .information import (ADSB, RADIO, VISUAL, Contact, InformationModel,
                          InformationParameters)
from .ruleengine import CONTINUE, GO_AROUND, Decision, Rule, RuleEngine

#: Pattern legs (pilot state).
ENTRY = 'ENTRY'
DOWNWIND = 'DOWNWIND'
BASE = 'BASE'
FINAL = 'FINAL'
GOING_AROUND = 'GO-AROUND'

#: Actions produced by the pilot rules.
EXTEND = 'EXTEND'
ORBIT = 'ORBIT'
TURN_BASE = 'TURN_BASE'


@dataclass(frozen=True)
class PatternPoint:
    """A point in the local runway frame [nm] (north, east of the threshold)."""
    north_nm: float
    east_nm: float

    def __add__(self, other: 'PatternPoint') -> 'PatternPoint':
        return PatternPoint(self.north_nm + other.north_nm,
                            self.east_nm + other.east_nm)

    def __sub__(self, other: 'PatternPoint') -> 'PatternPoint':
        return PatternPoint(self.north_nm - other.north_nm,
                            self.east_nm - other.east_nm)

    def __mul__(self, factor: float) -> 'PatternPoint':
        return PatternPoint(self.north_nm * factor, self.east_nm * factor)

    __rmul__ = __mul__

    def dot(self, other: 'PatternPoint') -> float:
        return self.north_nm * other.north_nm + self.east_nm * other.east_nm

    @property
    def length(self) -> float:
        return math.hypot(self.north_nm, self.east_nm)


class PatternGeometry:
    """Standard left-hand traffic pattern of one runway.

    Arguments:
    - threshold: (lat, lon) of the runway threshold
    - heading: true heading of the runway (landing direction) [deg]
    - elevation_ft: field elevation [ft]
    - offset_nm / downwind_nm / final_nm: pattern dimensions
    - altitude_agl_ft: pattern altitude above the field
    """

    def __init__(self, threshold: tuple[float, float], heading: float,
                 elevation_ft: float = 0.0, offset_nm: float | None = None,
                 downwind_nm: float | None = None, final_nm: float | None = None,
                 altitude_agl_ft: float | None = None) -> None:
        self.thr_lat, self.thr_lon = float(threshold[0]), float(threshold[1])
        self.heading = heading % 360.0
        radians = math.radians(self.heading)
        #: Landing direction and the normal to its left (pattern side).
        self.u = PatternPoint(math.cos(radians), math.sin(radians))
        self.left = PatternPoint(math.sin(radians), -math.cos(radians))

        self.offset_nm = cfg.PATTERN_OFFSET_NM if offset_nm is None else offset_nm
        self.downwind_nm = (cfg.PATTERN_DOWNWIND_NM if downwind_nm is None
                            else downwind_nm)
        self.final_nm = cfg.PATTERN_FINAL_NM if final_nm is None else final_nm
        altitude_agl = (cfg.PATTERN_ALTITUDE_AGL_FT if altitude_agl_ft is None
                        else altitude_agl_ft)

        self.threshold = PatternPoint(0.0, 0.0)
        self.abeam = self.left * self.offset_nm
        self.downwind_start = self.abeam + self.u * self.downwind_nm
        self.final_fix = self.u * (-self.final_nm)
        self.entry_join = (self.downwind_start + self.abeam) * 0.5
        self.pattern_alt_ft = float(elevation_ft) + altitude_agl

    # ------------------------------------------------------------------
    # Frames
    # ------------------------------------------------------------------
    def latlon(self, point: PatternPoint) -> tuple[float, float]:
        """Convert a local pattern point to (lat, lon)."""
        lat = self.thr_lat + point.north_nm / 60.0
        lon = self.thr_lon + point.east_nm / (60.0 * math.cos(
            math.radians(self.thr_lat)))
        return lat, lon

    def local(self, lat: float, lon: float) -> PatternPoint:
        """Convert a (lat, lon) position to the local pattern frame."""
        north = (lat - self.thr_lat) * 60.0
        east = ((lon - self.thr_lon) * 60.0
                * math.cos(math.radians(self.thr_lat)))
        return PatternPoint(north, east)

    def runway_distance(self, point: PatternPoint) -> float:
        """Distance from a point to the threshold [nm]."""
        return (point - self.threshold).length

    # ------------------------------------------------------------------
    # Legs and targets
    # ------------------------------------------------------------------
    @staticmethod
    def _segment_distance(point: PatternPoint, start: PatternPoint,
                          end: PatternPoint) -> float:
        segment = end - start
        length_squared = segment.dot(segment)
        if length_squared == 0.0:
            return (point - start).length
        t = max(0.0, min(1.0, (point - start).dot(segment) / length_squared))
        return (point - (start + segment * t)).length

    def leg(self, point: PatternPoint) -> str:
        """Which pattern leg a position belongs to."""
        if point.dot(self.u) > self.downwind_nm + 0.3:
            return ENTRY                  # still upwind of the downwind leg
        candidates = {
            DOWNWIND: self._segment_distance(point, self.downwind_start,
                                             self.abeam),
            BASE: self._segment_distance(point, self.abeam, self.final_fix),
            FINAL: self._segment_distance(point, self.final_fix,
                                          self.threshold),
        }
        return min(candidates, key=candidates.get)

    def target(self, leg: str, extended: int = 0) -> PatternPoint:
        """Point a pilot flies to on a leg; ``extended`` moves the base turn."""
        if leg == ENTRY:
            return self.entry_join
        if leg == DOWNWIND:
            return self.abeam - self.u * (cfg.PATTERN_EXTEND_NM * extended)
        if leg == BASE:
            return self.final_fix
        return self.threshold

    def glide_altitude(self, point: PatternPoint) -> float:
        """Height above the field on final (3 degree path, capped at pattern alt)."""
        distance = max(self.runway_distance(point), 0.0)
        return min(self.pattern_alt_ft,
                   max(cfg.APPROACH_MIN_HEIGHT_FT,
                       distance * cfg.APPROACH_GLIDE_FT_PER_NM))

    def leg_distance(self, leg: str) -> float:
        """Typical distance from a leg to the threshold [nm].

        This is what a radio call ("left downwind") lets another pilot infer:
        a leg name, not a position.
        """
        if leg == ENTRY:
            point = self.entry_join
        elif leg == DOWNWIND:
            point = (self.downwind_start + self.abeam) * 0.5
        elif leg == BASE:
            point = (self.abeam + self.final_fix) * 0.5
        else:
            point = self.final_fix * 0.5
        return self.runway_distance(point)

    @property
    def path_length_nm(self) -> float:
        """Length of the standard circuit from the entry to the threshold."""
        return ((self.downwind_start - self.entry_join).length
                + (self.entry_join - self.abeam).length
                + (self.abeam - self.final_fix).length
                + (self.final_fix - self.threshold).length)



# ---------------------------------------------------------------------------
# Pilot model
# ---------------------------------------------------------------------------
@dataclass
class Pilot:
    """What one pilot knows and has done so far."""
    acid: str
    leg: str = ENTRY
    point: PatternPoint = PatternPoint(0.0, 0.0)
    entry_time: float = 0.0
    extended: int = 0
    orbits: int = 0
    go_arounds: int = 0
    orbiting_until: float = 0.0
    reenter_after: float = 0.0
    committed: bool = False
    #: Last leg this pilot announced on the radio (avoids repeated calls).
    announced_leg: str = ''
    #: Speed factor of this aircraft relative to the C172 pattern speeds.
    speed_scale: float = 1.0
    #: Aircraft type, as heard on the radio ("C172", "BE36", ...).
    aircraft_type: str = ''
    #: True while the aircraft flies back into the pattern after a go-around.
    reentering: bool = False

    @property
    def orbiting(self) -> bool:
        return self.orbiting_until > 0.0


@dataclass(frozen=True)
class PatternParameters:
    """Thresholds of the pilot rules (defaults from :mod:`config`)."""
    go_around_nm: float = cfg.PATTERN_GO_AROUND_NM
    min_final_gap_s: float = cfg.PATTERN_MIN_FINAL_GAP_S
    pattern_speed_kt: float = cfg.PATTERN_SPEED_KT
    final_speed_kt: float = cfg.PATTERN_FINAL_SPEED_KT
    slow_speed_kt: float = cfg.PATTERN_SLOW_SPEED_KT
    extend_nm: float = cfg.PATTERN_EXTEND_NM
    orbit_s: float = cfg.PATTERN_ORBIT_S


@dataclass
class PatternContext:
    """What a rule may look at for one aircraft, one cycle."""
    now: float
    own: Pilot
    distance_nm: float               # to the threshold
    time_to_threshold: float         # my ETA at the threshold [s]
    runway_busy_until: float         # when the runway will actually be free [s]
    ahead_gap_s: float | None        # time gap to the aircraft ahead on final
    runway_clear: bool
    params: PatternParameters

    def cannot_make_it(self) -> bool:
        """True when I would arrive before the runway is free for me."""
        return self.now + self.time_to_threshold <= self.runway_busy_until


# PATH rules: continue, extend, orbit or go around.
def _runway_conflict(ctx: PatternContext) -> bool:
    return (ctx.own.leg == FINAL and ctx.cannot_make_it()
            and ctx.distance_nm <= ctx.params.go_around_nm)


def _too_early_on_downwind(ctx: PatternContext) -> bool:
    return ctx.own.leg == DOWNWIND and ctx.cannot_make_it()


def _much_too_early(ctx: PatternContext) -> bool:
    """Far too early: a 360 is cheaper than an endless downwind extension."""
    return (ctx.own.leg == DOWNWIND
            and ctx.now + ctx.time_to_threshold
            < ctx.runway_busy_until - ctx.params.orbit_s)


def _on_downwind(ctx: PatternContext) -> bool:
    return ctx.own.leg == DOWNWIND


def _on_base(ctx: PatternContext) -> bool:
    return ctx.own.leg == BASE


def _on_final(ctx: PatternContext) -> bool:
    return ctx.own.leg == FINAL


# SPEED rules.
def _slow_for_spacing(ctx: PatternContext) -> bool:
    return ctx.cannot_make_it()


def _established_ahead(ctx: PatternContext) -> bool:
    """An aircraft is already established on final and would be too close.

    This is 14 CFR 91.113(g): the aircraft on final has the right of way, and a
    pilot turning base may not cut in front of it.
    """
    return (ctx.own.leg == BASE and ctx.ahead_gap_s is not None
            and ctx.ahead_gap_s < ctx.params.min_final_gap_s)


def default_rules() -> list[Rule]:
    """The pilot rule set of the non-towered pattern."""
    return [
        Rule('runway_conflict', 'PATH', 90, _runway_conflict,
             lambda ctx: Decision(GO_AROUND, 'PATH', 'runway_conflict',
                                  'would reach the runway before it is free'),
             'AIM 4-3 / 14 CFR 91.113(g)'),
        Rule('orbit_for_spacing', 'PATH', 70,
             lambda ctx: _too_early_on_downwind(ctx) and _much_too_early(ctx),
             lambda ctx: Decision(ORBIT, 'PATH', 'orbit_for_spacing',
                                  '360 for spacing'),
             'AC 90-66C (spacing manoeuvres)'),
        Rule('extend_downwind', 'PATH', 50, _too_early_on_downwind,
             lambda ctx: Decision(EXTEND, 'PATH', 'extend_downwind',
                                  'extend downwind for the traffic ahead'),
             'AC 90-66C (downwind spacing)'),
        Rule('turn_base', 'PATH', 20, _on_downwind,
             lambda ctx: Decision(TURN_BASE, 'PATH', 'turn_base',
                                  'abeam the threshold, turn base'),
             'AC 90-66C (pattern legs)'),
        Rule('yield_to_final', 'PATH', 30, _established_ahead,
             lambda ctx: Decision(EXTEND, 'PATH', 'yield_to_final',
                                  'yield to the aircraft established on final'),
             '14 CFR 91.113(g)'),
        Rule('continue_base', 'PATH', 10, _on_base,
             lambda ctx: Decision(CONTINUE, 'PATH', 'continue_base',
                                  'turn final'),
             'AC 90-66C (pattern legs)'),
        Rule('continue_final', 'PATH', 5, _on_final,
             lambda ctx: Decision(CONTINUE, 'PATH', 'continue_final',
                                  'runway will be clear, continue to land'),
             'AIM 4-3'),
        Rule('join_pattern', 'PATH', 1,
             lambda ctx: ctx.own.leg == ENTRY,
             lambda ctx: Decision(CONTINUE, 'PATH', 'join_pattern',
                                  'join the downwind at 45 degrees'),
             'AC 90-66C (pattern entry)'),
        Rule('slow_for_spacing', 'SPEED', 60, _slow_for_spacing,
             lambda ctx: Decision('SET_SPEED', 'SPEED', 'slow_for_spacing',
                                  'slow down for the traffic ahead',
                                  ctx.params.slow_speed_kt),
             'AC 90-66C (visual following)'),
        Rule('final_speed', 'SPEED', 40, _on_final,
             lambda ctx: Decision('SET_SPEED', 'SPEED', 'final_speed',
                                  'approach speed on final',
                                  ctx.params.final_speed_kt),
             'AC 90-66C (stabilised approach)'),
        Rule('pattern_speed', 'SPEED', 10,
             lambda ctx: True,
             lambda ctx: Decision('SET_SPEED', 'SPEED', 'pattern_speed',
                                  'pattern speed',
                                  ctx.params.pattern_speed_kt),
             'modelling assumption'),
    ]


# ---------------------------------------------------------------------------
# Sequencer
# ---------------------------------------------------------------------------
class PatternSequencer(ArrivalSequencer):
    """Pilot self-sequencing in a VFR traffic pattern.

    There are no slots and no clearances: the class keeps the timeline
    bookkeeping of :class:`ArrivalSequencer` for the metrics, and adds the
    pattern state of every pilot, the runway-occupancy state and the pilot rules.
    """

    def __init__(self, geometry: PatternGeometry, runway: str | None = None,
                 params: PatternParameters | None = None,
                 information: InformationParameters | None = None,
                 seed: int = 0) -> None:
        self.params = params or PatternParameters()
        super().__init__(runway=runway or cfg.default_runway(), now=0.0,
                         approach_speed=self.params.final_speed_kt,
                         occupancy=cfg.PATTERN_RUNWAY_OCCUPANCY_S)
        self.geometry = geometry
        self.engine = RuleEngine(default_rules())
        self.information = InformationModel(information, seed=seed)
        self.pilots: dict[str, Pilot] = {}
        self.decisions: dict[str, dict] = {}
        self.audit: list[dict] = []
        self.rule_firings: dict[str, int] = {}
        self._last_rules: dict[tuple[str, str], str] = {}
        self.extends = 0
        self.orbits = 0
        #: Real spacing conflicts on final (new pairs only).
        self.conflicts = 0
        self._conflict_pairs: set[tuple[str, str]] = set()
        #: SkyNexius advisories (condition B).
        self.advisor = Advisor(min_gap_s=self.params.min_final_gap_s,
                               warn_margin_s=cfg.ADVISOR_WARN_MARGIN_S)
        self.advisor_enabled = cfg.ADVISOR_ENABLED
        self.advisories: list[Advisory] = []

    def set_advisor(self, enabled: bool) -> bool:
        """Switch the SkyNexius advisories on or off (condition B)."""
        self.advisor_enabled = bool(enabled)
        return self.advisor_enabled

    # ------------------------------------------------------------------
    # Queue and positions
    # ------------------------------------------------------------------
    def join(self, acid: str, eta: float, wake: str = 'M', now: float = 0.0,
             distance_nm: float = 0.0, height_ft: float = 0.0,
             speed_kt: float = 0.0, speed_scale: float = 1.0,
             aircraft_type: str = '') -> int:
        """A new aircraft enters the pattern."""
        position = super().join(acid, eta, wake, now, distance_nm, height_ft,
                                speed_kt)
        if position:
            if acid not in self.pilots:
                self.pilots[acid] = Pilot(acid=acid, entry_time=now)
            self.pilots[acid].speed_scale = float(speed_scale)
            if aircraft_type:
                self.pilots[acid].aircraft_type = aircraft_type
            self.information.register(acid)
            # The reference for the delay is the time the standard circuit takes
            unimpeded = (now + self.geometry.path_length_nm
                         / self.params.pattern_speed_kt * 3600.0)
            for arrival in self.queue:
                if arrival.acid == acid:
                    arrival.unimpeded_eta = unimpeded
        return position

    def update_position(self, acid: str, lat: float, lon: float,
                        height_ft: float, speed_kt: float,
                        now: float) -> PatternPoint | None:
        """Refresh the pilot's position and leg; returns the local point."""
        pilot = self.pilots.get(acid)
        if pilot is None:
            return None
        point = self.geometry.local(lat, lon)
        pilot.point = point
        distance = self.geometry.runway_distance(point)
        # A go-around pilot re-enters the pattern: it stays in "entry" until it
        # has flown back out of the final-approach region, otherwise it would be
        # classified on final again and go around in a loop.
        if pilot.reentering and distance > self.geometry.final_nm + 0.3:
            pilot.reentering = False
        pilot.leg = (ENTRY if pilot.reentering
                     else self.geometry.leg(point))
        eta = now + distance / max(speed_kt, 40.0) * 3600.0
        self.update_eta(acid, eta, distance_nm=distance, height_ft=height_ft,
                        speed_kt=speed_kt)
        return point

    def _ahead_gap(self, acid: str) -> float | None:
        """DEPRECATED: true gap to the aircraft ahead (not used by the pilots).

        Kept only as a diagnostic for the report: this was the "perfect
        information" assumption that the belief model replaced.
        """
        own = next((arrival for arrival in self.queue
                    if arrival.acid == acid), None)
        if own is None:
            return None
        ahead = [arrival for arrival in self.queue
                 if arrival.acid != acid
                 and self.pilots.get(arrival.acid) is not None
                 and self.pilots[arrival.acid].leg in (FINAL, BASE)
                 and arrival.distance_nm < own.distance_nm]
        if not ahead:
            return None
        nearest = max(ahead, key=lambda arrival: arrival.distance_nm)
        speed = max(own.speed_kt, 40.0)
        return max(0.0, (own.distance_nm - nearest.distance_nm) / speed * 3600.0)

    # ------------------------------------------------------------------
    # Decisions
    # ------------------------------------------------------------------
    def _log(self, ctx: PatternContext, decision: Decision) -> None:
        """Count rule changes and audit the manoeuvres."""
        key = (ctx.own.acid, decision.slot)
        if self._last_rules.get(key) == decision.rule:
            return
        self._last_rules[key] = decision.rule
        self.rule_firings[decision.rule] = self.rule_firings.get(
            decision.rule, 0) + 1
        if decision.action not in (EXTEND, ORBIT, GO_AROUND):
            return
        self.audit.append({'t': round(ctx.now, 1), 'acid': ctx.own.acid,
                           'leg': ctx.own.leg, 'rule': decision.rule,
                           'action': decision.action,
                           'reason': decision.reason})
        if len(self.audit) > 500:
            del self.audit[:100]

    def decide(self, now: float) -> dict[str, dict]:
        """Let every pilot decide for this cycle, from what it *believes*."""
        self.decisions = {}
        self._share_information(now)

        for arrival in list(self.queue):
            pilot = self.pilots.get(arrival.acid)
            if pilot is None:
                continue
            if pilot.orbiting_until and now >= pilot.orbiting_until:
                pilot.orbiting_until = 0.0

            belief = self.information.belief(arrival.acid)
            own_distance = arrival.distance_nm
            speed = max(arrival.speed_kt, 40.0)
            # Only what this pilot believes: the aircraft it thinks is ahead
            believed_ahead = belief.ahead(now,
                                          self.information.params.belief_decay_s,
                                          own_distance)
            if believed_ahead is not None and believed_ahead.distance_nm is not None:
                # Time gap between the two arrivals (used by the speed rules)
                gap = max(0.0, (own_distance - believed_ahead.distance_nm)
                          / speed * 3600.0)
                # The runway is free for me only min_final_gap after *their*
                # landing, not "gap + min_final_gap" (that would punish me for
                # being far out).
                ahead_eta = (now + believed_ahead.distance_nm / speed * 3600.0)
                runway_free_for_me = ahead_eta + self.params.min_final_gap_s
            else:
                gap = None
                runway_free_for_me = now
            # The runway: a pilot only knows it is blocked if it can see it
            busy_until = (self.runway_free_at
                          if self.information.sees_visually(own_distance) else now)
            busy_until = max(busy_until, runway_free_for_me)
            ctx = PatternContext(
                now=now, own=pilot, distance_nm=own_distance,
                time_to_threshold=own_distance / speed * 3600.0,
                runway_busy_until=busy_until, ahead_gap_s=gap,
                runway_clear=busy_until <= now, params=self.params)

            path = speed = None
            for decision in self.engine.evaluate(ctx, ('PATH', 'SPEED')):
                self._log(ctx, decision)
                if decision.slot == 'PATH':
                    path = decision
                else:
                    speed = decision

            if path is not None:
                if path.action == EXTEND:
                    # Extend once, when the aircraft reaches the current turn
                    # point (not every cycle, which would run away).
                    turn_point = self.geometry.target(DOWNWIND, pilot.extended)
                    if (pilot.point - turn_point).length < 0.15:
                        pilot.extended += 1
                        self.extends += 1
                elif path.action == ORBIT and not pilot.orbiting:
                    pilot.orbits += 1
                    self.orbits += 1
                    pilot.orbiting_until = now + self.params.orbit_s
                elif path.action == GO_AROUND:
                    self._send_around(pilot, now)
                    continue

            # ---- SkyNexius advisories (condition B) --------------------
            advisory = None
            if self.advisor_enabled:
                advisory = self.advisor.advise(
                    now, arrival.acid, own_distance, speed, belief,
                    self.information.params.belief_decay_s)
                if len(self.advisories) < 200:
                    self.advisories.append(advisory)
                if (advisory.kind == CONFLICT
                        and pilot.leg in (DOWNWIND, BASE)
                        and not pilot.orbiting):
                    # The warning turns a go-around on final into an early
                    # extension on the downwind.
                    path = Decision(EXTEND, 'PATH', 'advisory_conflict',
                                    advisory.message)

            self.decisions[arrival.acid] = {'path': path, 'speed': speed,
                                            'advisory': advisory}

        self._count_conflicts(now)
        return self.decisions

    # ------------------------------------------------------------------
    # Information: what the pilots can know
    # ------------------------------------------------------------------
    def _share_information(self, now: float) -> None:
        """Radio calls and surveillance update each pilot's belief."""
        # 1. Leg calls (a leg name, not a position)
        for acid, pilot in self.pilots.items():
            if pilot.leg == pilot.announced_leg:
                continue
            pilot.announced_leg = pilot.leg
            listeners = self.information.announce(now, acid, pilot.leg)
            if not listeners:
                continue
            distance = self.geometry.leg_distance(pilot.leg)
            for listener in listeners:
                self.information.belief(listener).learn(
                    Contact(acid, pilot.leg, distance, now, RADIO,
                            pilot.aircraft_type, self._speed_of(acid)))

        # 2. ADS-B In and what the pilot can see out of the window
        for acid in self.pilots:
            belief = self.information.belief(acid)
            for other, other_pilot in self.pilots.items():
                if other == acid:
                    continue
                distance = self.geometry.runway_distance(other_pilot.point)
                speed = self._speed_of(other)
                if self.information.has_adsb(acid, other):
                    belief.learn(Contact(
                        other, other_pilot.leg,
                        self.information.measured_distance(distance), now, ADSB,
                        other_pilot.aircraft_type, speed))
                elif self.information.sees_visually(
                        (other_pilot.point - pilot.point).length, traffic=True):
                    belief.learn(Contact(
                        other, other_pilot.leg,
                        self.information.measured_distance(distance), now, VISUAL,
                        other_pilot.aircraft_type, speed))

    def _speed_of(self, acid: str) -> float | None:
        """Groundspeed of an aircraft in the queue, when it is known."""
        arrival = next((item for item in self.queue if item.acid == acid), None)
        return None if arrival is None else arrival.speed_kt

    def _count_conflicts(self, now: float) -> None:
        """Real spacing conflicts on final, counted per new pair."""
        on_final = [(acid, pilot) for acid, pilot in self.pilots.items()
                    if pilot.leg == FINAL]
        pairs: set[tuple[str, str]] = set()
        speed = max(self.params.final_speed_kt, 40.0)
        for index, (acid_a, pilot_a) in enumerate(on_final):
            distance_a = self.geometry.runway_distance(pilot_a.point)
            for acid_b, pilot_b in on_final[index + 1:]:
                distance_b = self.geometry.runway_distance(pilot_b.point)
                gap = abs(distance_a - distance_b) / speed * 3600.0
                if gap < self.params.min_final_gap_s:
                    pair = tuple(sorted((acid_a, acid_b)))
                    pairs.add(pair)
                    if pair not in self._conflict_pairs:
                        self.conflicts += 1
        self._conflict_pairs = pairs

    def _send_around(self, pilot: Pilot, now: float) -> None:
        """The pilot breaks off and re-enters the pattern."""
        pilot.go_arounds += 1
        self.go_arounds += 1
        pilot.extended = 0
        pilot.orbiting_until = 0.0
        pilot.reenter_after = now + cfg.PATTERN_ORBIT_S
        pilot.reentering = True

    # ------------------------------------------------------------------
    # Results
    # ------------------------------------------------------------------
    def record_landing(self, acid: str, landing_time: float) -> dict | None:
        """Record a touchdown; the pilot lands when the runway is clear."""
        arrival = next((item for item in self.queue if item.acid == acid), None)
        if arrival is None:
            return None
        pilot = self.pilots.get(acid) or Pilot(acid=acid)
        self.queue.remove(arrival)
        if landing_time < self.runway_free_at:
            self.violations += 1          # landed while the runway was occupied
        landing = {
            'acid': acid, 'wake': arrival.wake,
            'unimpeded': round(arrival.unimpeded_eta, 1),
            'slot': round(arrival.slot, 1),
            'landing_time': round(landing_time, 1),
            'delay': round(max(0.0, landing_time - arrival.unimpeded_eta), 1),
            'assigned': 0.0, 'early': 0.0,
            'holding': round(pilot.orbits * self.params.orbit_s, 1),
            'fuel': round(arrival.fuel_kg, 1),
            'uncleared': False, 'separation_required': 0.0,
            'pattern_s': round(landing_time - pilot.entry_time, 1),
            'extends': pilot.extended, 'orbits': pilot.orbits,
            'go_arounds': pilot.go_arounds,
            'spacing_s': round(landing_time - self._last_landing_time, 1)
                         if self._last_landing_time is not None else 0.0,
        }
        self.landings.append(landing)
        self.runway_free_at = landing_time + self.occupancy
        self._last_landing_time = landing_time
        self.pilots.pop(acid, None)
        return landing

    def metrics(self, fuel_total: float = 0.0,
                fuel_holding: float = 0.0) -> dict:
        """Metrics of the pilot model, including pattern manoeuvres."""
        metrics = super().metrics(fuel_total, fuel_holding)
        pattern = [landing['pattern_s'] for landing in self.landings]
        metrics.update({
            'algorithm': 'RULES',
            'extends': self.extends,
            'orbits': self.orbits,
            'conflicts': self.conflicts,
            'radio_calls': self.information.calls_made,
            'radio_lost': self.information.calls_lost,
            'silent_aircraft': len(self.information.silent),
            'adsb_equipped': len(self.information.adsb_out),
            'advisor': self.advisor_enabled,
            'advisories': self.advisor.issued,
            'conflict_warnings': self.advisor.conflict_warnings,
            'avg_spacing_s': round(
                sum(landing.get('spacing_s', 0.0) for landing in self.landings[1:])
                / max(len(self.landings) - 1, 1), 1),
            'go_around_rate': round(self.go_arounds
                                    / max(self.go_arounds + len(self.landings), 1), 3),
            'avg_extends': round(
                sum(landing.get('extends', 0) for landing in self.landings)
                / max(len(self.landings), 1), 2),
            'avg_pattern_s': round(sum(pattern) / len(pattern), 1)
                             if pattern else 0.0,
            'rule_firings': dict(self.rule_firings),
        })
        return metrics

    def state(self, now: float = 0.0, fuel_total: float = 0.0,
              fuel_holding: float = 0.0) -> dict:
        """Published state, extended with the pattern and the audit trail."""
        state = self._state_from_slots(self.sequence(now), fuel_total,
                                      fuel_holding)
        state.update({
            'algorithm': 'RULES',
            'pattern': [{'acid': acid, 'leg': pilot.leg,
                         'type': pilot.aircraft_type,
                         'distance_nm': round(
                             self.geometry.runway_distance(pilot.point), 2),
                         'extends': pilot.extended, 'orbits': pilot.orbits,
                         'go_arounds': pilot.go_arounds}
                        for acid, pilot in self.pilots.items()],
            'audit': self.audit[-12:],
            'rules': self.engine.describe(),
            'information': self.information.describe(),
            # Condition B: what the pilots were told, and what each of them
            # believes right now. The portal needs both for the modes tab.
            'advisor_enabled': self.advisor_enabled,
            'advisories': [advisory.as_dict()
                           for advisory in self.advisories[-12:]],
            'beliefs': self._beliefs(now),
        })
        return state

    def _beliefs(self, now: float) -> dict[str, list[dict]]:
        """Each pilot's current picture, for the staff and pilot views."""
        decay = self.information.params.belief_decay_s
        return {acid: [contact.as_dict(now)
                       for contact in belief.active(now, decay)]
                for acid, belief in self.information.beliefs.items()}

    def clear(self) -> None:
        """Reset the pattern, the pilots and the statistics."""
        super().clear()
        self.pilots.clear()
        self.decisions.clear()
        self.audit.clear()
        self.rule_firings.clear()
        self._last_rules.clear()
        self.extends = 0
        self.orbits = 0
        self.conflicts = 0
        self._conflict_pairs.clear()
        self.advisor = Advisor(min_gap_s=self.params.min_final_gap_s,
                               warn_margin_s=cfg.ADVISOR_WARN_MARGIN_S)
        self.advisories.clear()





