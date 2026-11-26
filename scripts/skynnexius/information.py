"""Limited information: what a pilot at a non-towered field can actually know.

The point of this module is that a pilot never sees the truth. The picture is
pieced together from

* **radio calls** - occasional, leg names only, sometimes not made, sometimes
  missed, sometimes lost because two stations transmit at once,
* **ADS-B In** - only if the aircraft carries ADS-B Out *and* I have a receiver,
* **seeing the traffic** - only at short range, with a misjudged distance,

and every contact it holds is a *belief* that goes stale. This is the gap the
SkyNexius advisories are meant to close, so it must exist in the baseline.

The module is free of BlueSky imports and fully deterministic for a given seed.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field

#: Where a belief came from.
RADIO = 'RADIO'
ADSB = 'ADSB'
VISUAL = 'VISUAL'


@dataclass
class InformationParameters:
    """How good the information actually is (each value is a documented choice).

    The defaults describe a busy Saturday at a field without a tower, not an
    idealised world.
    """
    radio_enabled: bool = True
    adsb_enabled: bool = True
    visual_enabled: bool = True

    #: Chance a pilot makes the call when entering a leg.
    call_probability: float = 0.85
    #: Fraction of aircraft that never transmit at all.
    silent_fraction: float = 0.10
    #: Chance a listener misses a call that was made.
    miss_probability: float = 0.15
    #: Two calls closer together than this cancel each other ("stepped on") [s].
    step_on_window_s: float = 3.0

    #: Fraction of aircraft with ADS-B Out, and with ADS-B In in the cockpit.
    adsb_out_fraction: float = 0.50
    adsb_in_fraction: float = 0.35

    #: Visual detection: range, probability inside that range, distance error.
    #: The runway is seen from close in; other aircraft are seen across the
    #: pattern (a light aircraft is a small target, but the pattern is small).
    visual_range_nm: float = 1.5
    visual_range_traffic_nm: float = 3.0
    visual_probability: float = 0.80
    distance_error_nm: float = 0.4

    #: A contact that is not refreshed for this long is forgotten [s].
    belief_decay_s: float = 40.0
    #: Delay between forming a belief and acting on it [s].
    reaction_delay_s: float = 3.0


@dataclass
class Contact:
    """What one pilot believes about another aircraft.

    ``aircraft_type`` and ``speed_kt`` are optional: a radio call may carry the
    type ("Bonanza on final"), and ADS-B In carries the groundspeed. The
    advisor uses them to explain *why* an order is at risk, not just what it is.
    """
    acid: str
    leg: str | None
    distance_nm: float | None
    updated: float
    source: str = RADIO
    aircraft_type: str = ''
    speed_kt: float | None = None

    def as_dict(self, now: float = 0.0) -> dict:
        return {'acid': self.acid, 'leg': self.leg,
                'distance_nm': (None if self.distance_nm is None
                                else round(self.distance_nm, 2)),
                'source': self.source,
                'aircraft_type': self.aircraft_type,
                'speed_kt': (None if self.speed_kt is None
                             else round(self.speed_kt, 1)),
                'age_s': round(max(0.0, now - self.updated), 1)}


@dataclass
class Belief:
    """One pilot's picture of the traffic."""
    contacts: dict[str, Contact] = field(default_factory=dict)
    #: When this pilot last saw the runway blocked (-1 = never) [s].
    runway_busy_seen: float = -1.0

    def learn(self, contact: Contact) -> None:
        """Take in a new contact, keeping a position over a leg-only call."""
        existing = self.contacts.get(contact.acid)
        if (existing is not None and existing.source != RADIO
                and contact.source == RADIO):
            existing.leg = contact.leg      # a call refreshes the leg only
            existing.updated = contact.updated
            if contact.aircraft_type:
                existing.aircraft_type = contact.aircraft_type
            return
        if existing is not None:
            # Keep what the new report does not carry
            if not contact.aircraft_type:
                contact.aircraft_type = existing.aircraft_type
            if contact.speed_kt is None:
                contact.speed_kt = existing.speed_kt
        self.contacts[contact.acid] = contact

    def active(self, now: float, decay: float) -> list[Contact]:
        """Contacts that are still fresh (beliefs go stale)."""
        return [contact for contact in self.contacts.values()
                if now - contact.updated <= decay]

    def ahead(self, now: float, decay: float,
              own_distance: float) -> Contact | None:
        """The believed aircraft ahead of me on final (closest one)."""
        candidates = [contact for contact in self.active(now, decay)
                      if contact.leg in ('FINAL', 'BASE')
                      and contact.distance_nm is not None
                      and contact.distance_nm < own_distance]
        if not candidates:
            return None
        return max(candidates, key=lambda contact: contact.distance_nm)


class InformationModel:
    """Turns the true traffic into each pilot's belief."""

    def __init__(self, params: InformationParameters | None = None,
                 seed: int = 0) -> None:
        self.params = params or InformationParameters()
        self.rng = random.Random(seed)
        self.silent: set[str] = set()
        self.adsb_out: set[str] = set()
        self.adsb_in: set[str] = set()
        self.beliefs: dict[str, Belief] = {}
        self._calls: list[tuple[float, str]] = []
        self.calls_made = 0
        self.calls_lost = 0

    # ------------------------------------------------------------------
    # Equipment and habits of each aircraft
    # ------------------------------------------------------------------
    def register(self, acid: str) -> None:
        """Draw the equipment and habits of a new aircraft."""
        if acid in self.beliefs:
            return
        self.beliefs[acid] = Belief()
        if self.rng.random() < self.params.silent_fraction:
            self.silent.add(acid)
        if self.rng.random() < self.params.adsb_out_fraction:
            self.adsb_out.add(acid)
        if self.rng.random() < self.params.adsb_in_fraction:
            self.adsb_in.add(acid)

    def belief(self, acid: str) -> Belief:
        """The current belief of one pilot."""
        return self.beliefs.setdefault(acid, Belief())

    # ------------------------------------------------------------------
    # Radio
    # ------------------------------------------------------------------
    def announce(self, now: float, acid: str, leg: str) -> list[str]:
        """The pilot transmits a leg call; returns the listeners that heard it."""
        if not self.params.radio_enabled or acid in self.silent:
            return []
        if self.rng.random() > self.params.call_probability:
            return []
        stepped_on = any(abs(now - time) < self.params.step_on_window_s
                         for time, _ in self._calls)
        self._calls = [call for call in self._calls
                       if now - call[0] <= 30.0] + [(now, acid)]
        if stepped_on:
            self.calls_lost += 1
            return []
        self.calls_made += 1
        return [listener for listener in self.beliefs
                if listener != acid
                and self.rng.random() >= self.params.miss_probability]

    # ------------------------------------------------------------------
    # Surveillance
    # ------------------------------------------------------------------
    def has_adsb(self, listener: str, target: str) -> bool:
        """Can ``listener`` see ``target`` on its ADS-B display?"""
        return (self.params.adsb_enabled and target in self.adsb_out
                and listener in self.adsb_in)

    def sees_visually(self, distance_nm: float,
                      traffic: bool = False) -> bool:
        """Can I pick a target out of the window at this distance?"""
        if not self.params.visual_enabled:
            return False
        limit = (self.params.visual_range_traffic_nm if traffic
                 else self.params.visual_range_nm)
        if distance_nm > limit:
            return False
        return self.rng.random() < self.params.visual_probability

    def measured_distance(self, distance_nm: float) -> float:
        """A pilot's estimate of a distance is not the true distance."""
        error = self.params.distance_error_nm
        return max(0.0, distance_nm + self.rng.uniform(-error, error))

    def describe(self) -> dict:
        """The information environment, for the report and the portal."""
        return {'radio': self.params.radio_enabled,
                'adsb': self.params.adsb_enabled,
                'visual': self.params.visual_enabled,
                'silent': len(self.silent),
                'adsb_out': len(self.adsb_out),
                'adsb_in': len(self.adsb_in),
                'calls_made': self.calls_made,
                'calls_lost': self.calls_lost}

