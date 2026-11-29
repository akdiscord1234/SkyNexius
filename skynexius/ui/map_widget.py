"""Custom map widget: the runway, the pattern, tracks and ghosts.

This is SkyNexius's own picture, not a simulator radar. It draws:

* the runway from the real N57 threshold, heading and length;
* the four pattern legs the engine reasons about;
* measured tracks as heading arrows with callsign, altitude, speed and the
  classified leg;
* radio-only ghosts as dashed uncertainty circles with the leg that was heard;
* the predicted rank as a badge next to each aircraft.

All positions come from the same ``PatternGeometry`` the engine uses, so the
picture cannot disagree with the model.
"""

from __future__ import annotations

import math

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PyQt6.QtWidgets import QSizePolicy, QWidget

from ..engine.airport import PatternGeometry, default_geometry
from ..engine.types import Snapshot
from . import theme

#: Feet per nautical mile, for the runway length.
FT_PER_NM = 6076.12


class SkyMap(QWidget):
    """QPainter map of the traffic picture (no simulator dependency)."""

    def __init__(self, geometry: PatternGeometry | None = None,
                 minimum_size: tuple[int, int] = (520, 420),
                 parent=None) -> None:
        super().__init__(parent)
        self.geometry = geometry or default_geometry()
        self.snapshot: Snapshot | None = None
        #: True when the picture is older than the UI's staleness threshold.
        self.stale = False
        self.stale_age_s: float | None = None
        #: Half-width of the visible area [nm]. The pattern is ~3 nm across.
        self.extent_nm = 3.8
        self.setMinimumSize(*minimum_size)
        self.setSizePolicy(QSizePolicy.Policy.Expanding,
                           QSizePolicy.Policy.Expanding)

    # ------------------------------------------------------------------
    def set_snapshot(self, snapshot: Snapshot) -> None:
        """Show one engine update (called from the UI thread)."""
        self.snapshot = snapshot
        self.update()

    def clear(self) -> None:
        self.snapshot = None
        self.stale = False
        self.stale_age_s = None
        self.update()

    def set_stale(self, stale: bool, age_s: float | None) -> None:
        """Flag the picture as not current (no fresh engine update)."""
        changed = bool(stale) != self.stale or age_s != self.stale_age_s
        self.stale = bool(stale)
        self.stale_age_s = age_s
        if changed:
            self.update()

    def sizeHint(self):                       # noqa: N802 - Qt naming
        from PyQt6.QtCore import QSize
        return QSize(720, 560)

    # ------------------------------------------------------------------
    def _transform(self) -> tuple[float, float, float]:
        width = max(1, self.width())
        height = max(1, self.height())
        return (width / 2.0, height / 2.0,
                min(width, height) / (2.0 * self.extent_nm))

    @staticmethod
    def _to_px(point: tuple[float, float], cx: float, cy: float,
               scale: float) -> QPointF:
        return QPointF(cx + point[1] * scale, cy - point[0] * scale)

    # ------------------------------------------------------------------
    def paintEvent(self, event) -> None:      # noqa: N802 - Qt naming
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.fillRect(self.rect(), theme.BACKGROUND)
        cx, cy, scale = self._transform()
        self._draw_rings(painter, cx, cy, scale)
        self._draw_pattern(painter, cx, cy, scale)
        self._draw_runway(painter, cx, cy, scale)
        if self.snapshot is not None:
            self._draw_tracks(painter, cx, cy, scale)
        self._draw_chrome(painter, cx, cy, scale)
        painter.end()

    # ------------------------------------------------------------------
    def _draw_rings(self, painter: QPainter, cx: float, cy: float,
                    scale: float) -> None:
        pen = QPen(theme.BORDER)
        pen.setStyle(Qt.PenStyle.DashLine)
        pen.setWidthF(1.0)
        painter.setPen(pen)
        painter.setFont(theme.base_font(7))
        for distance_nm in (1, 2, 3):
            radius = distance_nm * scale
            painter.drawEllipse(QPointF(cx, cy), radius, radius)
            painter.setPen(theme.MUTED)
            painter.drawText(QPointF(cx + radius + 3.0, cy - 3.0),
                             f'{distance_nm} nm')
            painter.setPen(pen)

    def _draw_pattern(self, painter: QPainter, cx: float, cy: float,
                      scale: float) -> None:
        geometry = self.geometry
        route = [geometry.entry_join, geometry.downwind_start,
                 geometry.abeam, geometry.final_fix, geometry.threshold]
        polygon = QPolygonF([self._to_px(point, cx, cy, scale)
                             for point in route])
        pen = QPen(theme.PATTERN)
        pen.setStyle(Qt.PenStyle.DashLine)
        pen.setWidthF(1.4)
        painter.setPen(pen)
        painter.drawPolyline(polygon)

        painter.setFont(theme.base_font(7))
        painter.setPen(theme.MUTED)
        labels = (
            ('ENTRY', geometry.entry_join, geometry.downwind_start),
            ('DOWNWIND', geometry.downwind_start, geometry.abeam),
            ('BASE', geometry.abeam, geometry.final_fix),
            ('FINAL', geometry.final_fix, geometry.threshold),
        )
        for name, start, end in labels:
            midpoint = ((start[0] + end[0]) / 2.0, (start[1] + end[1]) / 2.0)
            position = self._to_px(midpoint, cx, cy, scale)
            painter.drawText(QPointF(position.x() + 4.0, position.y() - 4.0),
                             name)

    # ------------------------------------------------------------------
    def _draw_runway(self, painter: QPainter, cx: float, cy: float,
                     scale: float) -> None:
        geometry = self.geometry
        u = geometry.u
        left = geometry.left
        length_nm = geometry.airport.runway_length_ft / FT_PER_NM
        # 50 ft is 0.0082 nm: keep at least three pixels so the runway is
        # visible at pattern scale.
        half_width_nm = max(3.0 / max(scale, 1e-6), 0.0041)
        start = (0.0, 0.0)
        end = (u[0] * length_nm, u[1] * length_nm)
        corners = [
            (start[0] + left[0] * half_width_nm,
             start[1] + left[1] * half_width_nm),
            (end[0] + left[0] * half_width_nm,
             end[1] + left[1] * half_width_nm),
            (end[0] - left[0] * half_width_nm,
             end[1] - left[1] * half_width_nm),
            (start[0] - left[0] * half_width_nm,
             start[1] - left[1] * half_width_nm),
        ]
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(theme.RUNWAY)
        painter.drawPolygon(QPolygonF([self._to_px(corner, cx, cy, scale)
                                       for corner in corners]))

        pen = QPen(QColor('#475569'))
        pen.setStyle(Qt.PenStyle.DashLine)
        pen.setWidthF(1.0)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawLine(self._to_px(start, cx, cy, scale),
                         self._to_px(end, cx, cy, scale))

        # Threshold bars, so the landing direction is unambiguous.
        pen = QPen(theme.RUNWAY)
        pen.setWidthF(2.0)
        painter.setPen(pen)
        bar = 0.035
        painter.drawLine(
            self._to_px((-left[0] * bar, -left[1] * bar), cx, cy, scale),
            self._to_px((left[0] * bar, left[1] * bar), cx, cy, scale))

    # ------------------------------------------------------------------
    def _draw_tracks(self, painter: QPainter, cx: float, cy: float,
                     scale: float) -> None:
        snapshot = self.snapshot
        if snapshot is None:
            return
        ranks = {entry.callsign: entry.rank for entry in snapshot.order}
        limit = self.extent_nm * 1.5
        off_map = 0
        for track in snapshot.tracks:
            north, east = self.geometry.offset(track.lat_deg, track.lon_deg)
            if abs(north) > limit or abs(east) > limit:
                off_map += 1
                continue
            position = self._to_px((north, east), cx, cy, scale)
            if track.is_ghost:
                radius = max(6.0, track.sigma_nm * scale)
                pen = QPen(theme.GHOST)
                pen.setStyle(Qt.PenStyle.DashLine)
                pen.setWidthF(1.3)
                painter.setPen(pen)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawEllipse(position, radius, radius)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(theme.GHOST)
                painter.drawPolygon(QPolygonF([
                    QPointF(position.x(), position.y() - 4.0),
                    QPointF(position.x() + 4.0, position.y()),
                    QPointF(position.x(), position.y() + 4.0),
                    QPointF(position.x() - 4.0, position.y())]))
                label = (f'{track.callsign} {track.leg} radio '
                         f'+/-{track.sigma_nm:.1f} nm')
            else:
                angle = math.radians(track.trk_deg)
                size = 11.0
                tip = QPointF(position.x() + size * math.sin(angle),
                              position.y() - size * math.cos(angle))
                back_left = QPointF(
                    position.x() + size * 0.55 * math.sin(angle + 2.5),
                    position.y() - size * 0.55 * math.cos(angle + 2.5))
                back_right = QPointF(
                    position.x() + size * 0.55 * math.sin(angle - 2.5),
                    position.y() - size * 0.55 * math.cos(angle - 2.5))
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(theme.TRACK)
                painter.drawPolygon(QPolygonF([tip, back_left, back_right]))
                label = (f'{track.callsign} {track.alt_ft:.0f} ft '
                         f'{track.gs_kt:.0f} kt {track.leg}')
            painter.setPen(theme.TEXT)
            painter.setFont(theme.base_font(8))
            # Keep the label inside the widget: flip it to the left of the
            # symbol when the right edge would clip it.
            text_width = painter.fontMetrics().horizontalAdvance(label)
            label_x = position.x() + 13.0
            if label_x + text_width > self.width() - 6.0:
                label_x = max(6.0, position.x() - 13.0 - text_width)
            painter.drawText(QPointF(label_x, position.y() - 9.0), label)

            rank = ranks.get(track.callsign)
            if rank is not None:
                badge_x = min(max(position.x() - 17.0, 10.0),
                              self.width() - 10.0)
                badge = QPointF(badge_x, position.y() - 13.0)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(theme.WARNING if rank == 1 else theme.INFO)
                painter.drawEllipse(badge, 8.0, 8.0)
                painter.setPen(theme.BACKGROUND)
                painter.setFont(theme.base_font(8, True))
                painter.drawText(QRectF(badge.x() - 8.0, badge.y() - 8.0,
                                        16.0, 16.0),
                                 Qt.AlignmentFlag.AlignCenter, str(rank))

        if off_map:
            painter.setFont(theme.base_font(8))
            painter.setPen(theme.MUTED)
            painter.drawText(self.width() - 150, self.height() - 10,
                             f'{off_map} track(s) off map')

    # ------------------------------------------------------------------
    def _draw_chrome(self, painter: QPainter, cx: float, cy: float,
                     scale: float) -> None:
        airport = self.geometry.airport
        painter.setFont(theme.base_font(9, True))
        painter.setPen(theme.CAUTION)
        painter.drawText(10, 18, 'RECEIVE ONLY - ADVISORY ONLY')
        painter.setFont(theme.base_font(8))
        painter.setPen(theme.MUTED)
        painter.drawText(10, self.height() - 10,
                         f'{airport.code} rwy {airport.runway} - CTAF '
                         f'{airport.ctaf_mhz}')

        bar_px = scale
        x0 = 14.0
        y0 = self.height() - 30.0
        pen = QPen(theme.MUTED)
        pen.setWidthF(1.5)
        painter.setPen(pen)
        painter.drawLine(QPointF(x0, y0), QPointF(x0 + bar_px, y0))
        painter.drawLine(QPointF(x0, y0 - 4.0), QPointF(x0, y0 + 4.0))
        painter.drawLine(QPointF(x0 + bar_px, y0 - 4.0),
                         QPointF(x0 + bar_px, y0 + 4.0))
        painter.drawText(QPointF(x0, y0 - 8.0), '1 nm')

        nx = self.width() - 24.0
        ny = 28.0
        painter.setPen(QPen(theme.TEXT))
        painter.drawLine(QPointF(nx, ny + 12.0), QPointF(nx, ny - 6.0))
        painter.drawPolygon(QPolygonF([QPointF(nx, ny - 12.0),
                                       QPointF(nx - 4.0, ny - 2.0),
                                       QPointF(nx + 4.0, ny - 2.0)]))
        painter.drawText(QPointF(nx - 4.0, ny + 24.0), 'N')

        if self.stale:
            label = ('STALE' if self.stale_age_s is None
                     else f'STALE {self.stale_age_s:.0f} s')
            painter.setFont(theme.base_font(10, True))
            width = painter.fontMetrics().horizontalAdvance(label) + 20.0
            rect = QRectF(self.width() / 2.0 - width / 2.0, 34.0, width,
                          22.0)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(theme.WARNING)
            painter.drawRoundedRect(rect, 4.0, 4.0)
            painter.setPen(theme.BACKGROUND)
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, label)

        if self.snapshot is None:
            painter.setFont(theme.base_font(11))
            painter.setPen(theme.MUTED)
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter,
                             'No data yet - press Start simulation')
        elif not self.snapshot.tracks:
            painter.setFont(theme.base_font(11))
            painter.setPen(theme.MUTED)
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter,
                             'No traffic in the picture')
