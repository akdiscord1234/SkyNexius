"""Historical Statistics tab: matplotlib panels over saved runs only.

Every number on this page comes from :mod:`skynexius.storage.queries`, that is,
from rows written by a finished run. The tab never imports the engine, never
runs a simulation and never recomputes a metric; a panel with no stored rows
shows the exact text ``No data yet - run Model Testing`` instead of a zero.
"""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (QComboBox, QGroupBox, QHBoxLayout, QHeaderView,
                             QLabel, QPushButton, QStackedWidget, QTableWidget,
                             QTableWidgetItem, QVBoxLayout, QWidget)

from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.figure import Figure

from ..storage import DEFAULT_DB, Database, queries
from . import theme


def _style_axes(axes) -> None:
    """Dark chart styling matching the rest of the window."""
    axes.set_facecolor(theme.PANEL.name())
    axes.figure.set_facecolor(theme.PANEL.name())
    for spine in axes.spines.values():
        spine.set_color(theme.BORDER.name())
    axes.tick_params(colors=theme.MUTED.name(), labelsize=7)
    axes.title.set_color(theme.TEXT.name())
    axes.xaxis.label.set_color(theme.MUTED.name())
    axes.yaxis.label.set_color(theme.MUTED.name())
    axes.grid(True, color=theme.BORDER.name(), linewidth=0.5, alpha=0.6)
    axes.set_axisbelow(True)


def _grouped_bars(axes, models, series, ylabel: str = '') -> None:
    """Draw one bar per model per series, labelled with the value."""
    width = 0.8 / max(len(series), 1)
    for index, (label, values, colour) in enumerate(series):
        positions = [position + index * width for position in range(len(models))]
        drawn = [0.0 if value is None else value for value in values]
        bars = axes.bar(positions, drawn, width=width, label=label,
                        color=colour, edgecolor=theme.BORDER.name())
        for bar, value in zip(bars, values):
            if value is None:
                continue
            axes.annotate(f'{value:g}', (bar.get_x() + bar.get_width() / 2,
                                         bar.get_height()),
                          ha='center',
                          va='bottom' if value >= 0 else 'top',
                          fontsize=6, color=theme.TEXT.name())
    axes.set_xticks([position + width * (len(series) - 1) / 2
                     for position in range(len(models))])
    axes.set_xticklabels(models, fontsize=7)
    if ylabel:
        axes.set_ylabel(ylabel, fontsize=7)
    axes.legend(fontsize=6, facecolor=theme.PANEL.name(),
                edgecolor=theme.BORDER.name(), labelcolor=theme.TEXT.name())


class ChartPanel(QGroupBox):
    """A titled chart with an explicit empty state."""

    def __init__(self, title: str, parent=None, height: int = 200) -> None:
        super().__init__(title, parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        self.stack = QStackedWidget()
        self.empty = QLabel(queries.EMPTY_MESSAGE)
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty.setWordWrap(True)
        self.empty.setStyleSheet(f'color: {theme.MUTED.name()};')
        self.figure = Figure(figsize=(4.6, 2.2), dpi=100)
        self.canvas = FigureCanvasQTAgg(self.figure)
        self.canvas.setMinimumHeight(height)
        self.stack.addWidget(self.empty)
        self.stack.addWidget(self.canvas)
        layout.addWidget(self.stack)
        self.show_empty()

    def show_empty(self) -> None:
        self.stack.setCurrentWidget(self.empty)

    def show_chart(self) -> None:
        self.stack.setCurrentWidget(self.canvas)

    def clear(self) -> None:
        self.figure.clear()
        self.show_empty()

    def draw(self, painter) -> None:
        """Clear the figure and let ``painter(axes)`` draw the chart."""
        self.figure.clear()
        axes = self.figure.add_subplot(111)
        _style_axes(axes)
        painter(axes)
        self.figure.tight_layout()
        self.canvas.draw_idle()
        self.show_chart()


class StatsTab(QWidget):
    """Historical statistics read from saved results only."""

    def __init__(self, db_path=None, parent=None) -> None:
        super().__init__(parent)
        self.db_path = str(db_path or DEFAULT_DB)
        layout = QVBoxLayout(self)

        header = QHBoxLayout()
        self.summary_label = QLabel('')
        self.summary_label.setWordWrap(True)
        self.summary_label.setStyleSheet(f'color: {theme.TEXT.name()};')
        header.addWidget(self.summary_label, 1)
        header.addWidget(QLabel('Period'))
        self.period = QComboBox()
        self.period.addItems(list(queries.PERIODS))
        self.period.currentTextChanged.connect(lambda _text: self.refresh())
        header.addWidget(self.period)
        self.refresh_button = QPushButton('Refresh')
        self.refresh_button.clicked.connect(lambda: self.refresh())
        header.addWidget(self.refresh_button)
        layout.addLayout(header)

        self.order_panel = ChartPanel('Landing order accuracy and Kendall tau')
        self.quality_panel = ChartPanel('Breakdown precision and recall')
        self.timing_panel = ChartPanel('Warning lead time and false alerts per hour')
        self.traffic_panel = ChartPanel('Arrivals and departures by period')
        self.adoption_panel = ChartPanel(
            'Conflicts vs. advisory adoption - simulation results')
        for panel in (self.order_panel, self.quality_panel, self.timing_panel,
                      self.traffic_panel, self.adoption_panel):
            layout.addWidget(panel)

        self.aircraft_group = QGroupBox('Per-aircraft summary')
        aircraft_layout = QVBoxLayout(self.aircraft_group)
        self.aircraft_empty = QLabel(queries.EMPTY_MESSAGE)
        self.aircraft_empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.aircraft_empty.setStyleSheet(f'color: {theme.MUTED.name()};')
        self.aircraft_table = QTableWidget(0, 5)
        self.aircraft_table.setHorizontalHeaderLabels(
            ['Callsign', 'Runs', 'Landings', 'Best rank', 'Worst rank'])
        self.aircraft_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.Stretch)
        self.aircraft_table.setEditTriggers(
            QTableWidget.EditTrigger.NoEditTriggers)
        aircraft_layout.addWidget(self.aircraft_empty)
        aircraft_layout.addWidget(self.aircraft_table)
        layout.addWidget(self.aircraft_group)
        layout.addStretch(1)

        self.refresh()

    # ------------------------------------------------------------------
    def refresh(self) -> None:
        """Re-read every panel from the database; nothing is recomputed."""
        with Database(self.db_path) as db:
            summary = queries.summary(db)
            order = queries.order_accuracy(db)
            quality = queries.breakdown_quality(db)
            timing = queries.timing(db)
            arrivals = queries.arrivals_by_period(db, self.period.currentText())
            departures = queries.departures_by_period(
                db, self.period.currentText())
            aircraft = queries.aircraft_table(db)
            adoption = queries.adoption_levels(db)
        self._show_summary(summary)
        self._draw_order(order)
        self._draw_quality(quality)
        self._draw_timing(timing)
        self._draw_traffic(arrivals, departures)
        self._draw_adoption(adoption)
        self._show_aircraft(aircraft)

    def _show_summary(self, summary: dict) -> None:
        if not summary['runs']:
            self.summary_label.setText(queries.EMPTY_MESSAGE)
            return
        models = ', '.join(summary['models']) or 'none'
        parts = [f"{summary['runs']} saved run(s)",
                 f"{summary['runs_with_metrics']} scored"]
        if summary['hours']:
            parts.append(f"{summary['hours']:g} h")
        parts.append(f"{summary['landings']} landing(s)")
        parts.append(f"models: {models}")
        text = ' - '.join(parts)
        if not summary['runs_with_metrics']:
            text += (' - no scored run yet: a run without observed truth '
                     'stores no accuracy')
        self.summary_label.setText(text)

    @staticmethod
    def _labels(table: dict, metric: str) -> list[str]:
        """Model labels carrying the number of runs behind that metric."""
        labels = []
        for model in sorted(table):
            entry = table[model].get(metric)
            labels.append(f"{model} (n={entry['n'] if entry else 0})")
        return labels

    @staticmethod
    def _values(table: dict, metric: str) -> list:
        return [table[model][metric]['mean'] if metric in table[model] else None
                for model in sorted(table)]

    def _draw_order(self, table: dict) -> None:
        if not table:
            self.order_panel.clear()
            return
        labels = self._labels(table, 'landing_order_accuracy')
        accuracy = self._values(table, 'landing_order_accuracy')
        known = self._values(table, 'landing_order_accuracy_common')
        tau = self._values(table, 'kendall_tau')
        self.order_panel.draw(lambda axes: _grouped_bars(
            axes, labels,
            [('order accuracy (complete)', accuracy, theme.OK.name()),
             ('order accuracy (known aircraft)', known, theme.CAUTION.name()),
             ('Kendall tau', tau, theme.TRACK.name())],
            'fraction / tau'))

    def _draw_quality(self, table: dict) -> None:
        if not table:
            self.quality_panel.clear()
            return
        labels = self._labels(table, 'breakdown_precision')
        precision = self._values(table, 'breakdown_precision')
        recall = self._values(table, 'breakdown_recall')
        self.quality_panel.draw(lambda axes: _grouped_bars(
            axes, labels,
            [('precision', precision, theme.INFO.name()),
             ('recall', recall, theme.CAUTION.name())],
            'fraction'))

    def _draw_timing(self, table: dict) -> None:
        if not table:
            self.timing_panel.clear()
            return
        labels = self._labels(table, 'warning_lead_time_s')
        lead = self._values(table, 'warning_lead_time_s')
        false_rate = self._values(table, 'false_alerts_per_hour')

        def painter(axes) -> None:
            _grouped_bars(axes, labels,
                          [('lead time (s)', lead, theme.OK.name())],
                          'seconds')
            other = axes.twinx()
            positions = range(len(labels))
            other.plot(list(positions), [0.0 if v is None else v
                                         for v in false_rate],
                       marker='o', color=theme.WARNING.name(),
                       label='false alerts / h')
            other.set_ylabel('false alerts / h', fontsize=7,
                             color=theme.MUTED.name())
            other.tick_params(colors=theme.MUTED.name(), labelsize=7)
            other.legend(fontsize=6, facecolor=theme.PANEL.name(),
                         edgecolor=theme.BORDER.name(),
                         labelcolor=theme.TEXT.name())

        self.timing_panel.draw(painter)

    def _draw_traffic(self, arrivals: list[dict],
                      departures: list[dict]) -> None:
        if not arrivals:
            self.traffic_panel.clear()
            return
        periods = [row['period'] for row in arrivals]
        arrival_values = [row['arrivals'] for row in arrivals]
        by_period = {row['period']: row['departures'] for row in departures}
        departure_values = [by_period.get(period, 0) for period in periods]
        self.traffic_panel.draw(lambda axes: _grouped_bars(
            axes, periods,
            [('arrivals', arrival_values, theme.OK.name()),
             ('departures', departure_values, theme.TRACK.name())],
            'count'))

    def _draw_adoption(self, levels: list[dict]) -> None:
        if not levels:
            self.adoption_panel.clear()
            return
        labels = [f"{row['adoption']:.0%}" for row in levels]
        conflicts = [row.get('conflicts') for row in levels]
        self.adoption_panel.draw(lambda axes: _grouped_bars(
            axes, labels,
            [('conflicts', conflicts, theme.WARNING.name())], 'count'))

    def _show_aircraft(self, rows: list[dict]) -> None:
        if not rows:
            self.aircraft_empty.show()
            self.aircraft_table.hide()
            self.aircraft_table.setRowCount(0)
            return
        self.aircraft_empty.hide()
        self.aircraft_table.show()
        self.aircraft_table.setRowCount(len(rows))
        for index, row in enumerate(rows):
            values = [row['callsign'], row['runs'], row['landings'],
                      row['best_rank'] if row['best_rank'] is not None else '-',
                      row['worst_rank'] if row['worst_rank'] is not None else '-']
            for column, value in enumerate(values):
                self.aircraft_table.setItem(
                    index, column, QTableWidgetItem(str(value)))
