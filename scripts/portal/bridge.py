"""Qt bridge between the portal and a running BlueSky simulation.

The portal is an ordinary BlueSky client: it connects to the simulation server
on the same ZMQ ports as the QtGL application, subscribes to the shared-state
topics and sends stack commands to the active simulation node.

Subscriptions are made with ``raw=True`` so the callback signature is explicit:
regular messages arrive as their payload, shared-state messages as
``(action, data)``.
"""
from __future__ import annotations

import bluesky as bs
from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from bluesky.network.client import Client

#: Poll interval of the network client [ms].
POLL_INTERVAL = 50


class PortalClient(Client):
    """BlueSky client that forwards received data to Qt signals."""

    def __init__(self, bridge: 'BlueSkyBridge') -> None:
        super().__init__()
        self.bridge = bridge

        # Regular messages
        self.subscribe(b'SIMINFO').connect(self._on_siminfo, raw=True)
        self.subscribe(b'ECHO').connect(self._on_echo, raw=True)
        # Shared-state messages
        self.subscribe(b'ACDATA').connect(self._on_acdata, raw=True)
        self.subscribe(b'SKY_WX').connect(self._on_weather, raw=True)
        self.subscribe(b'SKY_RADIO').connect(self._on_radio, raw=True)
        self.subscribe(b'SKY_APRON').connect(self._on_apron, raw=True)
        self.subscribe(b'SKY_SEQ').connect(self._on_sequence, raw=True)

    def _on_siminfo(self, *data) -> None:
        """SIMINFO: (speed, simdt, simt, utc, ntraf, state, scenario)."""
        self.bridge.siminfo.emit(data)

    def _on_echo(self, text: str = '', flags=None, sender_id=None) -> None:
        """ECHO: console output of the simulation (sender_id is unused)."""
        self.bridge.echo.emit(text)

    def _on_acdata(self, _action, data: dict) -> None:
        self.bridge.acdata.emit(data)

    def _on_weather(self, _action, data: dict) -> None:
        self.bridge.weather.emit(data)

    def _on_radio(self, _action, data: dict) -> None:
        self.bridge.radio.emit(data)

    def _on_apron(self, _action, data: dict) -> None:
        self.bridge.apron.emit(data)

    def _on_sequence(self, _action, data: dict) -> None:
        self.bridge.sequence.emit(data)


class BlueSkyBridge(QObject):
    """Owns the BlueSky client and exposes its data and commands to the UI."""

    siminfo = pyqtSignal(object)
    acdata = pyqtSignal(object)
    weather = pyqtSignal(object)
    radio = pyqtSignal(object)
    apron = pyqtSignal(object)
    sequence = pyqtSignal(object)
    echo = pyqtSignal(str)
    connected = pyqtSignal(bool)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.client = PortalClient(self)
        self._connected = False

        # Keep the latest state of every topic for the widgets that read it
        self.latest: dict[str, dict] = {}
        self.weather.connect(lambda data: self.latest.__setitem__('weather', data))
        self.radio.connect(lambda data: self.latest.__setitem__('radio', data))
        self.apron.connect(lambda data: self.latest.__setitem__('apron', data))
        self.sequence.connect(lambda data: self.latest.__setitem__('sequence', data))

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._poll)
        self.timer.start(POLL_INTERVAL)

    # ------------------------------------------------------------------
    # Connection handling
    # ------------------------------------------------------------------
    def connect_server(self, hostname: str | None = None) -> None:
        """Connect to a BlueSky server (localhost by default)."""
        self.client.connect(hostname=hostname)

    def _poll(self) -> None:
        """Receive network data and process queued commands."""
        self.client.update()
        connected = self.client.act_id is not None
        if connected != self._connected:
            self._connected = connected
            self.connected.emit(connected)

    @property
    def is_connected(self) -> bool:
        return self._connected

    # ------------------------------------------------------------------
    # Commands
    # ------------------------------------------------------------------
    def send(self, command: str) -> None:
        """Queue a stack command for the active simulation node."""
        bs.stack.stack(command)

    def close(self) -> None:
        """Stop polling and close the network connection."""
        self.timer.stop()
        try:
            self.client.close()
        except KeyError:
            # The client was never connected, so nothing is registered with
            # the zmq poller and there is nothing to close.
            pass
