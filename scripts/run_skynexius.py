"""Start BlueSky with the SkyNexius simulation layers and the PyQt6 portal.

This is the entry point of the project:

1. BlueSky starts in ``server`` mode with the QtGL GUI, using this folder
   (``scripts``) as working directory. That makes BlueSky read ``settings.cfg``
   from here and load the simulation-layer plugins from ``plugins/`` next to it.
2. A scenario is generated (an arrival stream towards the configured airport)
   and handed to the simulation node that the server spawns.
3. The PyQt6 portal is started as a separate process, so it runs next to the
   BlueSky window and connects to the same simulation server.

Run with:  python scripts/run_skynexius.py
"""
from __future__ import annotations

import socket
import subprocess
import sys
from pathlib import Path

#: This folder is the working directory of this version of the project: it holds
#: settings.cfg, plugins/, portal/, scenario/ and the skynnexius package.
VERSION_ROOT = Path(__file__).resolve().parent
#: Repository root, so that ``scripts.*`` imports resolve.
REPO_ROOT = VERSION_ROOT.parent
sys.path.insert(0, str(REPO_ROOT))

import bluesky as bs

from scripts.scenario_builder import build_scenario
from scripts.skynnexius import config as cfg


def _port_in_use(port: int) -> bool:
    """Return True when something is already listening on a local port."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.25)
        return sock.connect_ex(('127.0.0.1', port)) == 0


def _check_network_ports() -> None:
    """Stop with a clear message when another BlueSky instance is running."""
    busy = [port for port in (bs.settings.send_port, bs.settings.recv_port)
            if _port_in_use(port)]
    if busy:
        raise SystemExit(
            'BlueSky is already running: port(s) '
            + ', '.join(str(port) for port in busy)
            + ' are in use. Close the other BlueSky instance and try again.')


def start_portal() -> subprocess.Popen:
    """Start the PyQt6 portal of this version as a separate process."""
    return subprocess.Popen([sys.executable, '-m', 'scripts.portal'],
                            cwd=str(REPO_ROOT))


def main() -> None:
    """Start BlueSky (server + QtGL GUI) and the portal."""
    # Server + QtGL GUI, with this version folder as BlueSky work directory so
    # that its settings.cfg and plugins/ are used.
    bs.init(mode='server', gui='qtgl', workdir=str(VERSION_ROOT))
    _check_network_ports()

    # Scenario for the simulation node the server is about to spawn. The airport
    # comes from the project configuration, so the scenario, the weather layer,
    # the apron and the portal always refer to the same airport. With
    # adsb_source = 'adsb' the traffic comes from the ADS-B layer instead, so no
    # scenario file is loaded.
    source = str(getattr(bs.settings, 'adsb_source', 'sim')).lower()
    if source == 'adsb':
        print('Traffic source: ADS-B (the scenario file is not used)')
        bs.server.startscn = None
    else:
        bs.server.startscn = str(build_scenario(airport=cfg.airport()))
    bs.server.start()

    # Operator portal, running next to the BlueSky window
    portal = start_portal()
    try:
        from bluesky.ui import qtgl
        qtgl.start()
    finally:
        # Make sure the portal closes when BlueSky is quit
        if portal.poll() is None:
            portal.terminate()
            try:
                portal.wait(timeout=5)
            except subprocess.TimeoutExpired:
                portal.kill()


if __name__ == '__main__':
    main()
