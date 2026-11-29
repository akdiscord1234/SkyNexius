"""Main window: Home plus the four tabs required by the project.

Home is the live Airport Staff view (with the Pilot View and Automated
Advisory pages behind its mode selector); Historical Statistics reads saved
runs from SQLite; Model Testing runs experiments and saves them; Settings
persists the engine tunables. No tab shows a placeholder number.
"""

from __future__ import annotations

from PyQt6.QtWidgets import QLabel, QMainWindow, QTabWidget

from ..engine import config as cfg
from .home_tab import HomeTab
from .settings_tab import SettingsTab
from .stats_tab import StatsTab
from .testing_tab import ModelTestingTab
from . import theme


class MainWindow(QMainWindow):
    """SkyNexius desktop window."""

    def __init__(self, popups_enabled: bool = True, db_path=None) -> None:
        super().__init__()
        airport = cfg.get_airport()
        self.setWindowTitle(f'SkyNexius - {airport.code} (receive only)')
        self.resize(1360, 900)

        self.home = HomeTab(popups_enabled=popups_enabled)
        self.stats = StatsTab(db_path=db_path)
        self.testing = ModelTestingTab(db_path=db_path)
        self.settings_tab = SettingsTab()
        tabs = QTabWidget()
        tabs.addTab(self.home, 'Home')
        tabs.addTab(self.stats, 'Historical Statistics')
        tabs.addTab(self.testing, 'Model Testing')
        tabs.addTab(self.settings_tab, 'Settings')
        # Re-read saved results whenever the statistics tab is opened, so a run
        # saved moments ago appears without restarting the application.
        tabs.currentChanged.connect(self._on_tab_changed)
        self.setCentralWidget(tabs)
        self.tabs = tabs

        self.receive_label = QLabel('RECEIVE ONLY - ADVISORY ONLY')
        self.receive_label.setStyleSheet(f'color: {theme.CAUTION.name()};')
        self.statusBar().addWidget(self.receive_label)
        self.airport_label = QLabel(
            f'{airport.code} rwy {airport.runway} - CTAF {airport.ctaf_mhz}')
        self.airport_label.setStyleSheet(f'color: {theme.MUTED.name()};')
        self.statusBar().addPermanentWidget(self.airport_label)

    def _on_tab_changed(self, index: int) -> None:
        """Refresh the statistics tab when it becomes visible."""
        if self.tabs.widget(index) is self.stats:
            self.stats.refresh()

    def closeEvent(self, event) -> None:      # noqa: N802 - Qt naming
        self.home.shutdown()
        self.testing.shutdown()
        super().closeEvent(event)
