"""Entry point of the SkyNexius portal.

The portal lives next to the simulation layers (``scripts``), which is also
BlueSky's working directory. Start it from the repository root, next to a
running BlueSky server:

    python -m scripts.portal

or start both with ``python scripts/run_skynexius.py``.
"""
from __future__ import annotations

import sys
from pathlib import Path

# Repo root: the folder that holds the scripts/ package, so that the absolute
# imports of this version (scripts.*) resolve
REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

import bluesky as bs
from PyQt6.QtWidgets import QApplication

from scripts.skynnexius.config import PROJECT_ROOT

from .bridge import BlueSkyBridge
from .window import PortalWindow


def main() -> int:
    """Start the portal: a BlueSky client with an operator front-end."""
    # Initialise BlueSky as a client. This loads the settings (network ports) of
    # this version and sets up the client-side command stack that the portal
    # uses to send commands to the simulation node.
    bs.init(mode='client', workdir=str(PROJECT_ROOT))

    app = QApplication(sys.argv[:1])
    bridge = BlueSkyBridge()
    window = PortalWindow(bridge)
    window.show()

    # Connect to the server that runs next to us and close cleanly on exit
    bridge.connect_server()
    app.aboutToQuit.connect(bridge.close)
    return app.exec()


if __name__ == '__main__':
    sys.exit(main())
