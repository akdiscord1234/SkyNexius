"""SkyNexius: receive-only, advisory-only traffic awareness for a non-towered field.

The package is split so that the engine can never reach a UI, a simulator or a
radio:

* :mod:`skynexius.engine` - pure Python decision logic (no Qt, no BlueSky,
  no sockets). It only ever sees :class:`~skynexius.engine.types.Observation`
  records coming from a :class:`~skynexius.engine.source.TrafficSource`.
* :mod:`skynexius.sources` - the traffic sources (replay, simulation, live
  receiver stub) and the sensor model that degrades them into what a pilot or
  ground station would actually see.
* :mod:`skynexius.ui` - PyQt6 presentation, added in later phases.

Nothing in this package supports transmitting: there is no transmitter code
path, and ``sources.live_receiver.TRANSMIT_SUPPORTED`` is ``False``.
"""

__version__ = '0.2.0'
ENGINE_VERSION = __version__
