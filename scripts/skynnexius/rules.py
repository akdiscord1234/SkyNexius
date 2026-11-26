"""Rule-based arrival sequencing: pilot-style IF-THEN decision rules.

At a non-towered airport nobody assigns a landing sequence. Each pilot builds a
picture from the CTAF radio, the standard traffic pattern, visual/ADS-B traffic
and the right-of-way rules of 14 CFR 91.113, and then decides: keep the
approach, slow down, extend, go around. The sequence is an *emergent* property
of those decisions.

This module implements that decision layer as an explicit rule set:

* every rule is a small object with a **slot** (``ORDER``, ``PATH`` or
  ``SPEED``), a priority, a condition over a :class:`RuleContext`, an action
  that produces a :class:`Decision`, and the **source** it comes from
  (14 CFR 91.113, FAA AC 90-66C, or an explicit modelling assumption);
* inside one slot the highest-priority matching rule wins, so rules do not
  block each other across slots;
* every firing is written to an **audit log**, which is what makes the result
  explainable (and comparable with a later learned policy).

:class:`RuleBasedSequencer` keeps the same public interface as
:class:`~scripts.skynnexius.fcfs.ArrivalSequencer`, so the simulation plugin,
the portal and the metrics are identical for both algorithms - only the
decision layer changes.

The class has no BlueSky imports and can be tested on its own.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from . import config as cfg
from .fcfs import Arrival, ArrivalSequencer, Slot, wake_category

#: Decision slots, in evaluation order.
ORDER = 'ORDER'
PATH = 'PATH'
SPEED = 'SPEED'
SLOTS = (ORDER, PATH, SPEED)

#: Actions a rule can produce.
PROMOTE = 'PROMOTE'        # move one position up the sequence
HOLD = 'HOLD'              # leave the approach and hold
CONTINUE = 'CONTINUE'      # keep the approach (optionally at a given speed)
GO_AROUND = 'GO_AROUND'    # break off the approach and re-enter
SET_SPEED = 'SET_SPEED'    # fly a commanded speed


@dataclass(frozen=True)
class RuleParameters:
    """Tunable thresholds of the rule set (defaults from :mod:`config`)."""
    go_around_nm: float = cfg.RULE_GO_AROUND_NM
    go_around_early_s: float = cfg.RULE_GO_AROUND_EARLY_S
    go_around_reentry_s: float = cfg.RULE_GO_AROUND_REENTRY_S
    max_delay_s: float = cfg.RULE_MAX_DELAY_S
    final_nm: float = cfg.RULE_FINAL_NM
    overtake_margin_s: float = cfg.RULE_OVERTAKE_MARGIN_S
    hold_enter_s: float = cfg.HOLD_ENTER_DELAY_S
    hold_exit_s: float = cfg.HOLD_EXIT_DELAY_S
    min_speed_kt: float = cfg.MIN_APPROACH_SPEED_KT
    max_speed_kt: float = cfg.MAX_APPROACH_SPEED_KT


@dataclass
class Ship:
    """Snapshot of one aircraft as the rules see it."""
    acid: str
    wake: str
    eta: float                 # re-planned ETA at the threshold [s]
    slot: float                # assigned landing slot [s]
    distance_nm: float         # to the threshold
    height_ft: float
    speed_kt: float            # current ground speed
    position: int              # 1-based position in the sequence
    holding: bool = False
    priority: bool = False     # emergency / declared priority

    @property
    def delay(self) -> float:
        """Expected delay against the current ETA [s]."""
        return max(0.0, self.slot - self.eta)


@dataclass
class RuleContext:
    """Everything a rule may look at for one aircraft, one cycle."""
    now: float
    own: Ship
    leader: Ship | None
    required_gap_s: float      # wake separation with the leader [s]
    params: RuleParameters


@dataclass
class Decision:
    """What a rule decided to do."""
    action: str
    slot: str
    rule: str
    reason: str
    speed_kt: float | None = None

    def as_dict(self) -> dict:
        return {'action': self.action, 'slot': self.slot, 'rule': self.rule,
                'reason': self.reason, 'speed_kt': self.speed_kt}


@dataclass(frozen=True)
class Rule:
    """One IF-THEN rule of the pilot decision model."""
    name: str
    slot: str
    priority: int
    condition: Callable[[RuleContext], bool]
    action: Callable[[RuleContext], Decision]
    source: str

    def as_dict(self) -> dict:
        return {'name': self.name, 'slot': self.slot,
                'priority': self.priority, 'source': self.source}


class RuleEngine:
    """Evaluates an ordered rule set: first matching rule per slot wins."""

    def __init__(self, rules: list[Rule] | None = None) -> None:
        self.rules = sorted(rules if rules is not None else default_rules(),
                            key=lambda rule: (SLOTS.index(rule.slot),
                                              -rule.priority))

    def evaluate(self, ctx: RuleContext,
                 slots: tuple[str, ...] = SLOTS) -> list[Decision]:
        """Return the decision of every requested slot (0 or 1 per slot)."""
        decisions: list[Decision] = []
        for slot in slots:
            for rule in self.rules:
                if rule.slot == slot and rule.condition(ctx):
                    decisions.append(rule.action(ctx))
                    break
        return decisions

    def describe(self) -> list[dict]:
        """The rule set, for the portal and for the report."""
        return [rule.as_dict() for rule in self.rules]


# ---------------------------------------------------------------------------
# Rule catalogue
# ---------------------------------------------------------------------------
# ORDER rules: when the aircraft may move up the sequence.
def _declare_priority(ctx: RuleContext) -> bool:
    return ctx.own.priority and ctx.own.position > 1


def _fairness_cap(ctx: RuleContext) -> bool:
    return (not ctx.own.priority and ctx.own.position > 1
            and ctx.own.delay > ctx.params.max_delay_s)


# PATH rules: hold, continue or go around.
def _lose_spacing(ctx: RuleContext) -> bool:
    """Too close to the threshold to slow down to the slot: go around.

    The aircraft would reach the runway noticeably before its slot, which would
    eat into the separation with the aircraft ahead. Only possible when the slot
    is later than the aircraft's own ETA (i.e. it was sequenced behind someone).
    """
    if ctx.own.distance_nm > ctx.params.go_around_nm:
        return False
    time_to_fly = ctx.own.distance_nm / max(ctx.own.speed_kt, 60.0) * 3600.0
    return ((ctx.own.slot - ctx.now)
            > time_to_fly + ctx.params.go_around_early_s)


def _resume_approach(ctx: RuleContext) -> bool:
    return ctx.own.holding and ctx.own.delay <= ctx.params.hold_exit_s


def _absorb_by_holding(ctx: RuleContext) -> bool:
    return not ctx.own.holding and ctx.own.delay > ctx.params.hold_enter_s


def _keep_approaching(ctx: RuleContext) -> bool:
    return not ctx.own.holding


# SPEED rules: what speed to fly (first match wins).
def _stabilise(ctx: RuleContext) -> bool:
    return ctx.own.distance_nm <= ctx.params.final_nm


def _would_overtake(ctx: RuleContext) -> bool:
    """A follower that would close in on the leader is slowed, never allowed to
    overtake it (14 CFR 91.113(f): the aircraft being overtaken has the right
    of way)."""
    return (ctx.leader is not None and ctx.own.position > 1
            and ctx.own.eta < (ctx.leader.slot - ctx.required_gap_s
                               + ctx.params.overtake_margin_s))


def _needs_metering(ctx: RuleContext) -> bool:
    return ctx.own.slot - ctx.now > 0.0


def _speed_for_slot(ctx: RuleContext) -> float:
    time_to_slot = max(ctx.own.slot - ctx.now, 1.0)
    required = ctx.own.distance_nm / (time_to_slot / 3600.0)
    return min(max(required, ctx.params.min_speed_kt), ctx.params.max_speed_kt)


def default_rules() -> list[Rule]:
    """The rule set of the rule-based sequencer."""
    return [
        # ---- sequence order -------------------------------------------
        Rule('declare_priority', ORDER, 90, _declare_priority,
             lambda ctx: Decision(PROMOTE, ORDER, 'declare_priority',
                                  'emergency / declared priority'),
             '14 CFR 91.113(c)'),
        Rule('fairness_cap', ORDER, 10, _fairness_cap,
             lambda ctx: Decision(PROMOTE, ORDER, 'fairness_cap',
                                  f'delay above {ctx.params.max_delay_s:.0f} s'),
             'modelling assumption (no starvation)'),
        # ---- hold / continue / go around ------------------------------
        Rule('lose_spacing', PATH, 80, _lose_spacing,
             lambda ctx: Decision(GO_AROUND, PATH, 'lose_spacing',
                                  'too close to the threshold for the slot'),
             'AC 90-66C (go-around), 14 CFR 91.113(g)'),
        Rule('resume_approach', PATH, 50, _resume_approach,
             lambda ctx: Decision(CONTINUE, PATH, 'resume_approach',
                                  'delay absorbed, resume the approach'),
             'AC 90-66C (spacing by extending the pattern)'),
        Rule('absorb_by_holding', PATH, 40, _absorb_by_holding,
             lambda ctx: Decision(HOLD, PATH, 'absorb_by_holding',
                                  'delay exceeds speed control authority'),
             'AC 90-66C (spacing), modelling assumption'),
        Rule('keep_approaching', PATH, 10, _keep_approaching,
             lambda ctx: Decision(CONTINUE, PATH, 'keep_approaching',
                                  'continue the approach'),
             'AC 90-66C (traffic pattern)'),
        # ---- speed ----------------------------------------------------
        Rule('stabilise', SPEED, 80, _stabilise,
             lambda ctx: Decision(SET_SPEED, SPEED, 'stabilise',
                                  'stabilised approach speed',
                                  ctx.params.min_speed_kt),
             'AC 90-66C (stabilised approach)'),
        Rule('would_overtake', SPEED, 60, _would_overtake,
             lambda ctx: Decision(SET_SPEED, SPEED, 'would_overtake',
                                  'slow down rather than overtake the leader',
                                  ctx.params.min_speed_kt),
             '14 CFR 91.113(f)'),
        Rule('needs_metering', SPEED, 10, _needs_metering,
             lambda ctx: Decision(SET_SPEED, SPEED, 'needs_metering',
                                  'speed to make the slot',
                                  _speed_for_slot(ctx)),
             'modelling assumption (speed control)'),
    ]


# ---------------------------------------------------------------------------
# Sequencer
# ---------------------------------------------------------------------------
class RuleBasedSequencer(ArrivalSequencer):
    """Arrival sequencing driven by pilot-style IF-THEN rules.

    It keeps the timeline model of :class:`ArrivalSequencer` (ETAs, wake
    separation, runway occupancy) and adds the decision layer: order rules may
    promote an aircraft, path rules decide hold / continue / go around, and
    speed rules decide the speed to fly. Every decision is audited.
    """

    def __init__(self, runway: str = '27R', now: float = 0.0,
                 approach_speed: float = None, occupancy: float = None,
                 separation_nm: dict | None = None,
                 params: RuleParameters | None = None) -> None:
        kwargs = {'runway': runway, 'now': now,
                  'separation_nm': separation_nm}
        if approach_speed is not None:
            kwargs['approach_speed'] = approach_speed
        if occupancy is not None:
            kwargs['occupancy'] = occupancy
        super().__init__(**kwargs)
        self.params = params or RuleParameters()
        self.engine = RuleEngine()
        self.priority: set[str] = set()
        self.go_arounds = 0
        self.promotions = 0
        self.rule_firings: dict[str, int] = {}
        self.audit: list[dict] = []
        self.decisions: dict[str, dict] = {}
        self._reentry_at: dict[str, float] = {}
        self._pending_go_arounds: list[str] = []
        self._last_rules: dict[tuple[str, str], str] = {}
        self._last_slots: list[Slot] = []

    # ------------------------------------------------------------------
    # Queue interface
    # ------------------------------------------------------------------
    def join(self, acid: str, eta: float, wake: str = 'M', now: float = 0.0,
             distance_nm: float = 0.0, height_ft: float = 0.0,
             speed_kt: float = 0.0) -> int:
        """Join the sequence, unless the aircraft is still going around."""
        blocked_until = self._reentry_at.get(acid)
        if blocked_until is not None:
            if now < blocked_until:
                return 0
            del self._reentry_at[acid]
        return super().join(acid, eta, wake, now, distance_nm, height_ft,
                            speed_kt)

    def declare_priority(self, acid: str) -> bool:
        """Give an aircraft priority (emergency): it is promoted immediately."""
        if self.position(acid) == 0:
            return False
        self.priority.add(acid)
        return True

    def pop_go_arounds(self) -> list[str]:
        """Aircraft that the rules sent around since the last call."""
        pending, self._pending_go_arounds = self._pending_go_arounds, []
        return pending

    # ------------------------------------------------------------------
    # Rule evaluation
    # ------------------------------------------------------------------
    def _ship(self, arrival: Arrival, slots: dict) -> Ship:
        slot = slots.get(arrival.acid)
        return Ship(acid=arrival.acid, wake=arrival.wake, eta=arrival.eta,
                    slot=arrival.slot if slot is None else slot.slot_time,
                    distance_nm=arrival.distance_nm,
                    height_ft=arrival.height_ft, speed_kt=arrival.speed_kt,
                    position=self.position(arrival.acid),
                    holding=arrival.holding_since is not None,
                    priority=arrival.acid in self.priority)

    def _context(self, arrival: Arrival, now: float,
                 slots: dict) -> RuleContext:
        position = self.position(arrival.acid)
        leader = None
        if position > 1:
            leader = self._ship(self.queue[position - 2], slots)
        gap = self.separation(leader.wake, arrival.wake) if leader else 0.0
        return RuleContext(now=now, own=self._ship(arrival, slots),
                           leader=leader, required_gap_s=gap,
                           params=self.params)

    def _log(self, ctx: RuleContext, decision: Decision) -> None:
        """Count rule changes and audit the decisions that matter."""
        name = decision.rule
        key = (ctx.own.acid, decision.slot)
        if self._last_rules.get(key) == name:
            return                      # still the same deciding rule
        self._last_rules[key] = name
        self.rule_firings[name] = self.rule_firings.get(name, 0) + 1
        if decision.action not in (PROMOTE, HOLD, GO_AROUND) and \
                name != 'resume_approach':
            return                      # speed/metering rules are not events
        self.audit.append({'t': round(ctx.now, 1), 'acid': ctx.own.acid,
                           'slot': decision.slot, 'rule': name,
                           'action': decision.action, 'reason': decision.reason,
                           'position': ctx.own.position})
        if len(self.audit) > 500:
            del self.audit[:100]

    # ------------------------------------------------------------------
    # Sequencing
    # ------------------------------------------------------------------
    def sequence(self, now: float = 0.0) -> list[Slot]:
        """Compute the slots, then apply the order, path and speed rules."""
        slots = super().sequence(now)
        slots_by_acid = {slot.acid: slot for slot in slots}

        # ---- ORDER rules: at most one promotion per cycle --------------
        for index in range(1, len(self.queue)):
            ctx = self._context(self.queue[index], now, slots_by_acid)
            decision = next(iter(self.engine.evaluate(ctx, (ORDER,))), None)
            if decision is None:
                continue
            self._log(ctx, decision)
            if decision.action == PROMOTE:
                self.queue.insert(index - 1, self.queue.pop(index))
                self.promotions += 1
                slots = super().sequence(now)
                slots_by_acid = {slot.acid: slot for slot in slots}
            break           # one order change per cycle keeps it deterministic

        # ---- PATH and SPEED rules for every arrival --------------------
        self.decisions.clear()
        for arrival in list(self.queue):
            ctx = self._context(arrival, now, slots_by_acid)
            path = speed = None
            for decision in self.engine.evaluate(ctx, (PATH, SPEED)):
                self._log(ctx, decision)
                if decision.slot == PATH:
                    path = decision
                else:
                    speed = decision
            if path is not None and path.action == GO_AROUND:
                self._go_around(arrival, now)
                continue
            self.decisions[arrival.acid] = {'path': path, 'speed': speed}

        self._last_slots = slots
        return slots

    def _go_around(self, arrival: Arrival, now: float) -> None:
        """Take an aircraft out of the sequence and block its re-entry."""
        acid = arrival.acid
        if self.position(acid):
            self.queue.remove(arrival)
        self.decisions.pop(acid, None)
        self.go_arounds += 1
        self._pending_go_arounds.append(acid)
        self._reentry_at[acid] = now + self.params.go_around_reentry_s

    # ------------------------------------------------------------------
    # Results
    # ------------------------------------------------------------------
    def metrics(self, fuel_total: float = 0.0,
                fuel_holding: float = 0.0) -> dict:
        """Performance metrics, including the rule statistics."""
        metrics = super().metrics(fuel_total, fuel_holding)
        metrics.update({'algorithm': 'RULES', 'go_arounds': self.go_arounds,
                        'promotions': self.promotions,
                        'rule_firings': dict(self.rule_firings)})
        return metrics

    def state(self, now: float = 0.0, fuel_total: float = 0.0,
              fuel_holding: float = 0.0) -> dict:
        """Published state, extended with the rule set and the audit trail."""
        slots = getattr(self, '_last_slots', None)
        if slots is None:
            slots = super().sequence(now)
        state = self._state_from_slots(slots, fuel_total, fuel_holding)
        state.update({'algorithm': 'RULES', 'rules': self.engine.describe(),
                      'audit': self.audit[-12:],
                      'priority': sorted(self.priority)})
        return state

    def clear(self) -> None:
        """Reset the sequencer, its rules and its statistics."""
        super().clear()
        self.priority.clear()
        self.go_arounds = 0
        self.promotions = 0
        self.rule_firings.clear()
        self.audit.clear()
        self.decisions.clear()
        self._reentry_at.clear()
        self._pending_go_arounds.clear()
        self._last_rules.clear()
        self._last_slots = []

