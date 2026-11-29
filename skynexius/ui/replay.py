"""Replay stored frames through the map: no engine, no source, no new numbers.

The frames come from ``Database.frames()``; the panel only selects one and
hands it to the same ``SkyMap`` the Home tab uses.
"""

from __future__ import annotations

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (QComboBox, QHBoxLayout, QLabel, QPushButton,
                             QSlider, QVBoxLayout, QWidget)

from ..engine.airport import PatternGeometry
from ..engine.types import Snapshot
from . import theme
from .map_widget import SkyMap

#: Wall-clock interval per frame for the speed selector [ms].
SPEEDS_MS = (300, 150, 75)


class ReplayPanel(QWidget):
    """Play/pause/speed/slider over a list of stored snapshots."""

    frame_changed = pyqtSignal(object)

    def __init__(self, geometry: PatternGeometry | None = None,
                 parent=None) -> None:
        super().__init__(parent)
        self.frames: list[Snapshot] = []
        self.index = 0
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.map = SkyMap(geometry, minimum_size=(320, 220))
        layout.addWidget(self.map, 1)

        controls = QHBoxLayout()
        self.play_button = QPushButton('Play')
        self.play_button.setEnabled(False)
        self.play_button.clicked.connect(self.toggle)
        controls.addWidget(self.play_button)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(0, 0)
        self.slider.valueChanged.connect(self._on_slider)
        controls.addWidget(self.slider, 1)
        self.speed = QComboBox()
        self.speed.addItems(['1x', '2x', '4x'])
        self.speed.currentIndexChanged.connect(self._apply_speed)
        controls.addWidget(self.speed)
        layout.addLayout(controls)
        self.label = QLabel('no stored frames')
        self.label.setStyleSheet(f'color: {theme.MUTED.name()};')
        layout.addWidget(self.label)

    # ------------------------------------------------------------------
    def set_frames(self, frames) -> None:
        """Load a stored frame stream and show its first frame."""
        self.frames = list(frames)
        self.index = 0
        self.timer.stop()
        self.play_button.setText('Play')
        self.play_button.setEnabled(bool(self.frames))
        self.slider.blockSignals(True)
        self.slider.setRange(0, max(0, len(self.frames) - 1))
        self.slider.setValue(0)
        self.slider.blockSignals(False)
        self._show()

    def toggle(self) -> None:
        if not self.frames:
            return
        if self.timer.isActive():
            self.timer.stop()
            self.play_button.setText('Play')
        else:
            self.timer.start(self._interval_ms())
            self.play_button.setText('Pause')

    def _interval_ms(self) -> int:
        return SPEEDS_MS[self.speed.currentIndex()]

    def _apply_speed(self, _index: int) -> None:
        if self.timer.isActive():
            self.timer.start(self._interval_ms())

    def _tick(self) -> None:
        if not self.frames:
            self.timer.stop()
            return
        self.index = (self.index + 1) % len(self.frames)
        self._show()

    def _on_slider(self, value: int) -> None:
        if not self.frames:
            return
        self.index = min(max(0, value), len(self.frames) - 1)
        self._show()

    def _show(self) -> None:
        if not self.frames:
            self.map.clear()
            self.label.setText('no stored frames')
            return
        snapshot = self.frames[self.index]
        self.map.set_snapshot(snapshot)
        self.label.setText(f'frame {self.index + 1}/{len(self.frames)}  '
                           f't={snapshot.t_s:.0f} s')
        self.slider.blockSignals(True)
        self.slider.setValue(self.index)
        self.slider.blockSignals(False)
        self.frame_changed.emit(snapshot)
