"""Breakdown detector: warn before the predicted landing order falls apart.

Four ways the order can break down, each visible from observations alone:

* ``spacing``  - the predicted gap at the threshold is below the required
  minimum (warning) or inside the warning margin (caution);
* ``order``    - an adjacent pair's order probability is below
  ``order_probability_min``: the ranks are effectively a coin toss;
* ``runway``   - the predicted first arrival is earlier than the runway will be
  free (warning: a go-around is likely);
* ``report``   - the radio says one leg and the track geometry looks like
  another (the "said vs. happening" panel).

Hysteresis is mandatory here; without it a 1 Hz stream would produce dozens of
identical alerts per minute. An alert is raised after ``escalate_updates``
consistent updates, cleared after ``deescalate_updates``, and a warning is not
re-raised inside ``warning_cooldown_s``. Every raised alert keeps a stable id
for the (kind, aircraft) pair so the UI can acknowledge or snooze it.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from . import config as cfg
from .order import OrderResult
from .types import (CAUTION, INFO, PATTERN_LEGS, SEVERITY_RANK, Track,
                    UNKNOWN, WARNING, Breakdown)


@dataclass
class _Candidate:
    kind: str
    severity: str
    aircraft: tuple[str, ...]
    gap_s: float | None = None
    probability: float | None = None
    explanation: str = ''
    hint: str | None = None
    observed_leg: str | None = None


@dataclass
class _AlertState:
    severity: str
    #: Raised and not yet cleared: presence is independent of severity so a
    #: downgrade cannot make an alert vanish for a few updates.
    active: bool = False
    up: int = 0
    down: int = 0
    last_warning_s: float = -1.0e9


@dataclass
class BreakdownDetector:
    """Tracks alert state across updates and returns the active breakdowns."""

    settings: cfg.EngineSettings = field(default_factory=cfg.EngineSettings)
    _states: dict[str, _AlertState] = field(default_factory=dict)
    _seen: dict[str, _Candidate] = field(default_factory=dict)

    def reset(self) -> None:
        self._states.clear()
        self._seen.clear()

    # ------------------------------------------------------------------
    def update(self, now_s: float, tracks: list[Track],
               order_result: OrderResult,
               runway_free_at_s: float) -> tuple[Breakdown, ...]:
        candidates = self._candidates(now_s, tracks, order_result,
                                      runway_free_at_s)
        for key, candidate in candidates.items():
            state = self._states.get(key)
            if state is None:
                state = _AlertState(severity=candidate.severity, up=1)
                self._states[key] = state
                continue
            if not state.active:
                state.up += 1
                state.down = 0
                if state.up >= self.settings.escalate_updates:
                    state.active = True
                    state.severity = candidate.severity
                continue
            if SEVERITY_RANK[candidate.severity] > SEVERITY_RANK[state.severity]:
                state.up += 1
                state.down = 0
                if state.up >= self.settings.escalate_updates:
                    state.severity = candidate.severity
            elif SEVERITY_RANK[candidate.severity] < SEVERITY_RANK[state.severity]:
                # A lower severity still needs consistent evidence, and the
                # alert stays active throughout: the condition has not gone.
                state.down += 1
                state.up = 0
                if state.down >= self.settings.escalate_updates:
                    state.severity = candidate.severity
                    state.down = 0
            else:
                state.up = 0
                state.down = 0

        for key in list(self._states):
            if key in candidates:
                self._seen[key] = candidates[key]
                continue
            state = self._states[key]
            # Keep the alert visible while it clears: hysteresis must not make
            # a warning vanish on the first update without a candidate.
            state.down += 1
            if state.down >= self.settings.deescalate_updates:
                del self._states[key]
                self._seen.pop(key, None)

        active = []
        for key, state in self._states.items():
            candidate = self._seen.get(key)
            if candidate is None:
                continue
            if not state.active:
                continue
            severity = state.severity
            if (severity == WARNING
                    and now_s - state.last_warning_s
                    < self.settings.warning_cooldown_s):
                severity = CAUTION
            elif severity == WARNING:
                state.last_warning_s = now_s
            active.append(Breakdown(
                breakdown_id=key, kind=candidate.kind, severity=severity,
                aircraft=candidate.aircraft, t_s=now_s,
                gap_s=candidate.gap_s, probability=candidate.probability,
                explanation=candidate.explanation, hint=candidate.hint,
                observed_leg=candidate.observed_leg))
        active.sort(key=lambda item: (-SEVERITY_RANK[item.severity],
                                      item.breakdown_id))
        return tuple(active)

    # ------------------------------------------------------------------
    def _candidates(self, now_s: float, tracks: list[Track],
                    order_result: OrderResult,
                    runway_free_at_s: float) -> dict[str, _Candidate]:
        """Every breakdown visible in this update, before hysteresis."""
        found: dict[str, _Candidate] = {}
        entries = order_result.entries
        min_gap_s = self.settings.min_gap_s
        margin_s = self.settings.warn_margin_s

        for index in range(len(entries) - 1):
            leader, follower = entries[index], entries[index + 1]
            gap_s = follower.eta_s - leader.eta_s
            if gap_s < min_gap_s + margin_s:
                severity = WARNING if gap_s < min_gap_s else CAUTION
                key = f'spacing|{follower.callsign}|{leader.callsign}'
                found[key] = _Candidate(
                    kind='spacing', severity=severity,
                    aircraft=(follower.callsign, leader.callsign),
                    gap_s=gap_s,
                    explanation=(f'predicted gap {gap_s:.0f} s, minimum '
                                 f'{min_gap_s:.0f} s'))
            probability = order_result.probability(leader.callsign,
                                                   follower.callsign)
            if (probability is not None
                    and probability < self.settings.order_probability_min):
                key = f'order|{leader.callsign}|{follower.callsign}'
                found[key] = _Candidate(
                    kind='order', severity=INFO,
                    aircraft=(leader.callsign, follower.callsign),
                    probability=probability,
                    explanation=(f'order probability {probability:.2f} with '
                                 f'{follower.callsign}'))

        if entries and runway_free_at_s > now_s:
            first = entries[0]
            if first.eta_s < runway_free_at_s:
                key = f'runway|{first.callsign}'
                found[key] = _Candidate(
                    kind='runway', severity=WARNING,
                    aircraft=(first.callsign,),
                    gap_s=max(0.0, first.eta_s - now_s),
                    explanation=(f'runway occupied for another '
                                 f'{runway_free_at_s - now_s:.0f} s, next '
                                 f'arrival in {first.eta_s - now_s:.0f} s'))

        for track in tracks:
            hint = track.leg_hint
            if track.is_ghost or not hint or hint == UNKNOWN:
                continue
            if (hint in PATTERN_LEGS and track.leg in PATTERN_LEGS
                    and hint != track.leg):
                key = f'report|{track.callsign}|{hint}|{track.leg}'
                found[key] = _Candidate(
                    kind='report', severity=CAUTION,
                    aircraft=(track.callsign,),
                    explanation=(f'radio call says {hint}, track geometry '
                                 f'says {track.leg}'),
                    hint=hint, observed_leg=track.leg)
        return found
