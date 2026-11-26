"""Automated UNICOM advisory: one brief, informational reply on the CTAF.

A conversational agent on a shared safety frequency is the wrong idea: 47 CFR
87.219 requires automated UNICOM responses to be brief (well under one minute),
and 87.213(c) keeps the content informational. AC 90-66 asks pilots to keep the
CTAF to safety-essential calls, so a back-and-forth conversation would tie up
the frequency for everyone.

This module therefore scopes the automated advisory to what is defensible:

* **one request, one reply** - a rate limit stops a second answer within
  :data:`config.UNICOM_RATE_LIMIT_S`,
* **information only** - the broadcast states the traffic and the runway in use
  and never issues an instruction (no "cleared", "follow", "you are number..."),
* **brief** - a hard word limit and a duration estimate against the one-minute
  limit of 87.219.

The trigger is deliberately *not* the word "advisory": pilots say "traffic
advisory" in normal calls, so a word trigger would fire by accident. The portal
sends the request from an explicit mic-click button instead, the way existing
automated UNICOMs are keyed.

No BlueSky imports: the radio plugin wires this model into the simulation.
"""

from __future__ import annotations

from dataclasses import dataclass

from . import config as cfg

#: Phrases that turn a broadcast into an instruction. A compliant broadcast
#: contains none of them (87.213(c): information only).
DIRECTIVE_PHRASES = ('cleared', 'follow', 'maintain', 'expect', 'advise',
                     'instruct', 'expedite', 'you are', 'number ', 'sequence',
                     'hold ', 'contact ', 'squawk', 'continue')

#: Aircraft type -> the model name a pilot would say on the radio.
TYPE_NAMES = {
    'C152': 'Cessna 152', 'C172': 'Skyhawk', 'C182': 'Skylane',
    'SR22': 'Cirrus', 'BE35': 'Bonanza', 'BE36': 'Bonanza',
    'PA28': 'Cherokee', 'PA46': 'Malibu', 'M20': 'Mooney',
    'E190': 'jet', 'A320': 'airliner',
}

#: Pattern leg -> the way it is said on the CTAF.
LEG_PHRASES = {
    'ENTRY': 'entering the pattern',
    'DOWNWIND': 'downwind',
    'BASE': 'on base',
    'FINAL': 'on final',
    'GO-AROUND': 'going around',
}

#: Small numbers spelled the way pilots say them.
NUMBERS = {1: 'one', 2: 'two', 3: 'three', 4: 'four', 5: 'five',
           6: 'six', 7: 'seven', 8: 'eight', 9: 'nine', 10: 'ten'}


@dataclass(frozen=True)
class TrafficItem:
    """One aircraft as it appears in an automated broadcast."""
    acid: str
    aircraft_type: str = ''
    leg: str = ''
    distance_nm: float | None = None

    def describe(self) -> str:
        """Say this aircraft the way a pilot would on the CTAF."""
        name = TYPE_NAMES.get(self.aircraft_type.upper(),
                              self.aircraft_type or 'aircraft')
        leg = LEG_PHRASES.get(self.leg.upper(), self.leg.lower() or 'inbound')
        if self.distance_nm is None:
            return f'{name} {leg}'
        miles = max(int(round(self.distance_nm)), 1)
        return f'{name} {leg}, {NUMBERS.get(miles, miles)} miles'


@dataclass(frozen=True)
class Broadcast:
    """One automated transmission, with its compliance check."""
    text: str
    words: int
    seconds: float
    violations: tuple[str, ...] = ()
    t: float = 0.0

    @property
    def ok(self) -> bool:
        """True when the broadcast respects 87.219 and 87.213(c)."""
        return not self.violations

    def as_dict(self) -> dict:
        return {'text': self.text, 'words': self.words,
                'seconds': round(self.seconds, 1),
                'violations': list(self.violations), 'ok': self.ok,
                't': round(self.t, 1)}


def airport_callsign(name: str) -> str:
    """Short airport name for a radio call ("New Garden Airport, PA" -> "New Garden")."""
    short = str(name or '').split(',')[0].strip()
    for suffix in (' Airport', ' Airpark', ' Airfield', ' Field'):
        if short.endswith(suffix):
            short = short[:-len(suffix)].strip()
    return short or 'Airport'


def check_compliance(text: str) -> dict:
    """Check one broadcast against 87.219 (brief) and 87.213(c) (information).

    Returns ``{'ok', 'words', 'seconds', 'violations'}``.
    """
    words = len(text.split())
    seconds = words / max(cfg.UNICOM_WORDS_PER_SECOND, 0.1)
    violations: list[str] = []
    if words > cfg.UNICOM_MAX_WORDS:
        violations.append(f'{words} words > {cfg.UNICOM_MAX_WORDS}')
    if seconds > cfg.UNICOM_MAX_SECONDS:
        violations.append(f'{seconds:.0f} s > {cfg.UNICOM_MAX_SECONDS:.0f} s')
    lowered = text.lower()
    for phrase in DIRECTIVE_PHRASES:
        if phrase in lowered:
            violations.append(f'instruction phrase "{phrase.strip()}"')
    return {'ok': not violations, 'words': words,
            'seconds': round(seconds, 1), 'violations': violations}


def build_broadcast(traffic: list[TrafficItem], airport: str,
                    runway: str, t: float = 0.0) -> Broadcast:
    """Build the single informational reply for one request.

    The wording is deliberately flat: "traffic: Bonanza straight-in, four miles",
    never "you are number two, follow the Bonanza".
    """
    callsign = airport_callsign(airport)
    items = [item.describe() for item in traffic[:cfg.UNICOM_MAX_TRAFFIC]]
    if items:
        body = 'Traffic: ' + '; '.join(items) + '.'
    else:
        body = 'No traffic reported inbound.'
    text = (f'{callsign} traffic, automated advisory. {body} '
            f'Runway {runway} in use. SkyNexius, automated.')
    checked = check_compliance(text)
    return Broadcast(text=text, words=checked['words'],
                     seconds=checked['seconds'],
                     violations=tuple(checked['violations']), t=t)


class AdvisoryService:
    """The automated UNICOM: one request, one brief informational reply.

    Arguments:
    - enabled: whether the service answers at all (set by the ADVISORY mode)
    - rate_limit_s: minimum interval between two replies [s]
    """

    def __init__(self, enabled: bool = False,
                 rate_limit_s: float | None = None) -> None:
        self.enabled = bool(enabled)
        self.rate_limit_s = (cfg.UNICOM_RATE_LIMIT_S if rate_limit_s is None
                             else float(rate_limit_s))
        self.last_t = -1.0e9
        self.requests = 0
        self.replies = 0
        self.refused = 0
        self.last: Broadcast | None = None

    def set_enabled(self, enabled: bool) -> bool:
        self.enabled = bool(enabled)
        return self.enabled

    def request(self, now: float, traffic: list[TrafficItem], airport: str,
                runway: str) -> Broadcast | None:
        """Answer one request; ``None`` when the service is off or rate-limited."""
        self.requests += 1
        if not self.enabled:
            self.refused += 1
            return None
        if now - self.last_t < self.rate_limit_s:
            self.refused += 1
            return None
        broadcast = build_broadcast(traffic, airport, runway, t=now)
        self.last_t = now
        self.replies += 1
        self.last = broadcast
        return broadcast

    def describe(self) -> dict:
        return {'enabled': self.enabled,
                'rate_limit_s': self.rate_limit_s,
                'requests': self.requests,
                'replies': self.replies,
                'refused': self.refused,
                'last': self.last.as_dict() if self.last else None}
