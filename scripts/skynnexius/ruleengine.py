"""Minimal rule engine shared by the sequencing models.

A rule is a small object with a decision *slot*, a priority, a condition over a
context, an action producing a :class:`Decision`, and the source it comes from.
Inside one slot the highest-priority matching rule wins, so rules do not block
each other across slots.

(The straight-in rule sequel that used to live in ``rules.py`` was replaced by
the pilot model in :mod:`skynnexius.pattern`; only this engine is kept.)
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

#: Decision slots, in evaluation order.
ORDER = 'ORDER'
PATH = 'PATH'
SPEED = 'SPEED'
SLOTS = (ORDER, PATH, SPEED)

#: Actions a rule can produce.
PROMOTE = 'PROMOTE'
HOLD = 'HOLD'
CONTINUE = 'CONTINUE'
GO_AROUND = 'GO_AROUND'
SET_SPEED = 'SET_SPEED'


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
    """One IF-THEN rule."""
    name: str
    slot: str
    priority: int
    condition: Callable[[object], bool]
    action: Callable[[object], Decision]
    source: str

    def as_dict(self) -> dict:
        return {'name': self.name, 'slot': self.slot,
                'priority': self.priority, 'source': self.source}


class RuleEngine:
    """Evaluates an ordered rule set: first matching rule per slot wins."""

    def __init__(self, rules: list[Rule]) -> None:
        self.rules = sorted(rules, key=lambda rule: (SLOTS.index(rule.slot),
                                                     -rule.priority))

    def evaluate(self, ctx, slots: tuple[str, ...] = SLOTS) -> list[Decision]:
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
