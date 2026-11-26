"""SkyNexius: run a BlueSky scenario in the graphical application.

Entry point of the project. It uses the BlueSky Python API to start the
simulation server together with the QtGL graphical user interface (the
BlueSky desktop application), and feeds it a scenario with an airport and
five aircraft flying around it.

Run with:  python run_skynexius_old.py
"""

from __future__ import annotations

import socket

import bluesky as bs

from scenario_builder import build_scenario


def _port_in_use(port: int) -> bool:
    """Return True when something is already listening on a local port."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.25)
        return sock.connect_ex(('127.0.0.1', port)) == 0


def _check_network_ports() -> None:
    """Stop with a clear message when another BlueSky instance is running.

    BlueSky uses fixed ports for the server, so a second instance cannot bind
    them. Without this check the GUI would silently connect to the instance
    that is already running instead of showing our scenario.
    """
    busy = [port for port in (bs.settings.send_port, bs.settings.recv_port)
            if _port_in_use(port)]
    if busy:
        raise SystemExit(
            'BlueSky is already running: port(s) '
            + ', '.join(str(port) for port in busy)
            + ' are in use. Close the other BlueSky instance and try again.')


def main() -> None:
    """Start BlueSky (server + QtGL GUI) with the SkyNexius scenario."""
    # Initialise BlueSky as a simulation server with the QtGL GUI. The server
    # spawns the simulation node, and the GUI connects to it as a client.
    # This also loads the navigation database used by the scenario builder.
    bs.init(mode='server', gui='qtgl')

    # Fail clearly instead of connecting to a BlueSky instance that is already
    # running on the default ports.
    _check_network_ports()

    # Build the scenario with the Python API and hand it to the server, which
    # passes it to the simulation node it spawns (node argument --scenfile).
    # The scenario is loaded at simulation start with the IC command.
    bs.server.startscn = str(build_scenario())

    # Start the simulation server thread: this spawns the simulation node
    bs.server.start()

    # Run the QtGL application. This blocks until the user quits BlueSky.
    from bluesky.ui import qtgl
    qtgl.start()


if __name__ == '__main__':
    main()

