"""Radio communication layer (CTAF / ground / tower / ATIS).

The :class:`Radio` model simulates the voice channel around the airport: every
transmission is time-stamped, tagged with sender and frequency, and kept in a
rolling transcript that the portal displays. It also produces the standard
phraseology for pushback, taxi, departure and arrival calls, so the other
layers (apron, FCFS) can "talk" on the frequency without duplicating text.

No BlueSky imports: the radio plugin wires this model into the simulation.
"""

from __future__ import annotations

import string
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone

from . import config as cfg

#: Phraseology templates per call type: (text template, channel).
_PHRASES = {
    'pushback': ('{apt} Ground, {acid}, stand {stand}, request pushback', 'GND'),
    'pushback_approved': ('{acid}, pushback approved, face {hdg:03.0f} degrees',
                          'GND'),
    'taxi': ('{apt} Ground, {acid}, stand {stand}, taxi to runway {rwy}', 'GND'),
    'taxi_approved': ('{acid}, taxi to holding point runway {rwy}, via {taxiway}',
                      'GND'),
    'departure': ('{apt} Traffic, {acid}, departing runway {rwy}, {apt}', 'CTAF'),
    'arrival': ('{apt} Traffic, {acid}, {dist:.0f} miles final runway {rwy}, '
                'full stop, {apt}', 'CTAF'),
    'inbound': ('{apt} Traffic, {acid}, inbound {dist:.0f} miles, descending, '
                '{apt}', 'CTAF'),
    'hold_short': ('{apt} Tower, {acid}, holding short runway {rwy}, ready', 'TWR'),
    'clearance': ('{acid}, runway {rwy}, cleared for take-off, wind {wind:03.0f} '
                  'degrees {speed:.0f} knots', 'TWR'),
    'readback': ('Cleared for take-off runway {rwy}, {acid}', 'TWR'),
    'queue_position': ('{acid}, number {pos} in departure sequence, expect '
                       '{wait:.0f} minutes delay', 'TWR'),
    'holding': ('{acid}, hold at present position, expect {wait:.0f} minutes '
                'delay', 'TWR'),
    'resume': ('{acid}, resume the approach, expect {wait:.0f} minutes delay',
               'TWR'),
    'landing': ('{apt} Traffic, {acid}, landing runway {rwy}, vacating, {apt}',
                'CTAF'),
    'atis': ('{apt} information {letter}, wind {wind:03.0f} degrees {speed:.0f} '
             'knots, visibility {vis:.0f}, runway {rwy} in use', 'ATIS'),
}


@dataclass
class Transmission:
    """A single radio transmission."""
    clock: str
    sender: str
    channel: str
    text: str
    kind: str = 'voice'

    def as_dict(self) -> dict:
        return {'clock': self.clock, 'sender': self.sender,
                'channel': self.channel, 'text': self.text, 'kind': self.kind}

    def line(self) -> str:
        """Single-line representation for the transcript."""
        return f'{self.clock} [{self.channel}] {self.sender}: {self.text}'


class Radio:
    """Radio and phraseology model for one airport.

    Arguments:
    - airport: ICAO code used in the calls
    - frequencies: mapping of channel name to frequency [MHz]
    - maxlog: number of transmissions kept in the transcript
    """

    def __init__(self, airport: str | None = None,
                 frequencies: dict[str, str] | None = None,
                 maxlog: int = 200) -> None:
        self.airport = (airport or cfg.airport()).upper()
        self.frequencies = dict(frequencies if frequencies is not None
                                else cfg.frequencies(self.airport))
        self.log: deque[Transmission] = deque(maxlen=maxlog)
        self._transmission_count = 0

    # ------------------------------------------------------------------
    # Transcript
    # ------------------------------------------------------------------
    def transmit(self, sender: str, text: str, channel: str = 'CTAF',
                 kind: str = 'voice', clock: str | None = None) -> Transmission:
        """Record a transmission on a channel."""
        transmission = Transmission(
            clock=clock or datetime.now(timezone.utc).strftime('%H:%M:%S'),
            sender=sender, channel=channel.upper(), text=text, kind=kind)
        self.log.append(transmission)
        self._transmission_count += 1
        return transmission

    def phrase(self, calltype: str, **kwargs) -> tuple[str, str]:
        """Return the (text, channel) of a standard call.

        Missing fields are filled with defaults so a call never fails because
        of incomplete information.
        """
        if calltype not in _PHRASES:
            raise KeyError(f'Unknown call type {calltype}')
        template, channel = _PHRASES[calltype]
        kwargs.setdefault('apt', self.airport)
        kwargs.setdefault('rwy', '18C')
        kwargs.setdefault('wind', 0.0)
        kwargs.setdefault('speed', 0.0)
        kwargs.setdefault('vis', 9999.0)
        kwargs.setdefault('dist', 0.0)
        kwargs.setdefault('hdg', 0.0)
        kwargs.setdefault('pos', 1)
        kwargs.setdefault('wait', 0.0)
        kwargs.setdefault('taxiway', 'A')
        kwargs.setdefault('letter', self.atis_letter())
        kwargs.setdefault('stand', '-')
        kwargs.setdefault('acid', 'UNKNOWN')
        try:
            return template.format(**kwargs), channel
        except (KeyError, ValueError):
            return template, channel

    def call(self, calltype: str, clock: str | None = None,
             **kwargs) -> Transmission:
        """Transmit a standard call and return the resulting transmission."""
        text, channel = self.phrase(calltype, **kwargs)
        return self.transmit(kwargs.get('acid', 'ATC'), text, channel,
                             kind=calltype, clock=clock)

    def atis_letter(self) -> str:
        """Current ATIS information letter (A-Z, cycling)."""
        index = (self._transmission_count // 12) % len(string.ascii_uppercase)
        return string.ascii_uppercase[index]

    def clear(self) -> None:
        """Empty the transcript (used on simulation reset)."""
        self.log.clear()

    # ------------------------------------------------------------------
    # Serialisation
    # ------------------------------------------------------------------
    def state(self) -> dict:
        """State dictionary published to clients."""
        return {
            'frequencies': dict(self.frequencies),
            'atis_letter': self.atis_letter(),
            'count': self._transmission_count,
            'transcript': [tx.as_dict() for tx in list(self.log)[-40:]],
        }