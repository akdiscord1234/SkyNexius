"""Colours and fonts shared by the SkyNexius widgets (dark, low-glare)."""

from __future__ import annotations

from PyQt6.QtGui import QColor, QFont

BACKGROUND = QColor('#0b1220')
PANEL = QColor('#111a2b')
BORDER = QColor('#1f2c44')
TEXT = QColor('#e2e8f0')
MUTED = QColor('#94a3b8')
TRACK = QColor('#38bdf8')
GHOST = QColor('#f59e0b')
RUNWAY = QColor('#cbd5e1')
PATTERN = QColor('#334155')
INFO = QColor('#60a5fa')
CAUTION = QColor('#fbbf24')
WARNING = QColor('#f87171')
OK = QColor('#34d399')
ADVISORY_BANNER = QColor('#b45309')

SEVERITY_COLOURS = {'info': INFO, 'caution': CAUTION, 'warning': WARNING}


def base_font(size: int = 9, bold: bool = False) -> QFont:
    font = QFont('Segoe UI', size)
    font.setBold(bold)
    return font
