"""Live receiver: readsb (1090 MHz) and dump978 (978 MHz), receive only.

**Status: stub.** Phase 1 only fixes the interface and the safety property; the
network decoding is implemented in a later phase. Until then ``start()`` raises
:class:`NotImplementedError` and the UI shows the source as unavailable.

Safety, by construction:

* :data:`TRANSMIT_SUPPORTED` is ``False`` and nothing in this module can open a
  transmit path - a receiver has no transmitter, and 47 CFR 87.213(c) forbids
  SkyNexius from controlling an aircraft in any case;
* the only planned network calls are HTTP GETs of the receivers' read-only JSON
  endpoints (``readsb``: ``/data/aircraft.json``, ``dump978``: ``/data/stats``);
* no serial port, no SDR, no ``socket.send`` - there is nothing to key.

The two receivers are complementary: 1090ES carries the ADS-B Out position of
most equipped aircraft, 978 MHz (UAT) carries the traffic information service
that many light aircraft around a non-towered field actually use.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..engine import config as cfg
from ..engine.source import SourceMeta
from ..engine.types import Observation

#: There is no transmitter in this software, at all.
TRANSMIT_SUPPORTED = False

#: Reason shown in the UI while the receiver is a stub.
NOT_IMPLEMENTED_REASON = ('live receiver is a receive-only stub: readsb/dump978 '
                          'decoding is not implemented in this phase')


@dataclass
class LiveReceiver:
    """Read-only receiver source (interface only in this phase)."""

    airport: cfg.AirportSpec = field(default_factory=cfg.get_airport)
    readsb_url: str = 'http://127.0.0.1:8080'
    dump978_url: str = 'http://127.0.0.1:8081'
    poll_interval_s: float = 1.0
    enabled: bool = False
    meta: SourceMeta = field(init=False)

    def __post_init__(self) -> None:
        self.meta = SourceMeta(
            kind='LIVE', name='readsb 1090 / dump978 978 (stub)',
            notes={'readsb_url': self.readsb_url,
                   'dump978_url': self.dump978_url,
                   'transmit_supported': TRANSMIT_SUPPORTED,
                   'reason': NOT_IMPLEMENTED_REASON})

    def start(self) -> None:
        raise NotImplementedError(NOT_IMPLEMENTED_REASON)

    def observations(self, now_s: float) -> list[Observation]:
        return []

    def stop(self) -> None:
        pass

    @property
    def finished(self) -> bool:
        return True
