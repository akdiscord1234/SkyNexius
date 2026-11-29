"""Start the SkyNexius desktop application.

    python -m skynexius.ui

Receive-only and advisory-only: the window has no transmit control and the
status bar says so permanently.
"""

from __future__ import annotations

import sys

from PyQt6.QtWidgets import QApplication

from .main_window import MainWindow

STYLESHEET = """
QWidget { background-color: #0b1220; color: #e2e8f0; }
QTableWidget { background: #111a2b; gridline-color: #1f2c44; }
QHeaderView::section { background: #1f2c44; color: #e2e8f0; padding: 3px; }
QPushButton { background: #1f2c44; padding: 4px 10px; border-radius: 4px; }
QPushButton:disabled { color: #64748b; }
QComboBox { background: #1f2c44; padding: 3px; }
QTabBar::tab { background: #111a2b; padding: 6px 12px; }
QTabBar::tab:selected { background: #1f2c44; }
"""


def main(argv=None) -> int:
    """Create the application, show the window and enter the event loop."""
    app = QApplication(argv if argv is not None else sys.argv[:1])
    app.setApplicationName('SkyNexius')
    app.setStyleSheet(STYLESHEET)
    window = MainWindow()
    # Shutdown must not depend on the window manager delivering closeEvent:
    # whenever the application quits, stop the worker thread first.
    app.aboutToQuit.connect(window.home.shutdown)
    app.aboutToQuit.connect(window.testing.shutdown)
    window.show()
    return app.exec()
