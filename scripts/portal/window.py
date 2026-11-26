"""PyQt6 portal window for the SkyNexius simulation layers.

The window shows the traffic picture and gives the operator control over the
weather, the radio, the arrival sequencing (algorithm choice, arrival queue and
run metrics), the ADS-B traffic source and the operating mode. It runs as a
separate process next to the BlueSky QtGL application and talks to the same
simulation node through :class:`portal.bridge.BlueSkyBridge`.

The three operating modes are the three user roles of the project:

* **Airport staff** - an air traffic control tower's awareness, without any of
  its authority: read-only, and no landing clearance at a non-towered field.
* **Pilot** - advice and warnings for the selected aircraft, as it flies, also
  spoken aloud so the pilot hears the same text the portal shows.
* **Automated advisory** - one brief informational reply on the CTAF, in the
  narrow scope 47 CFR 87.219 and 87.213(c) allow.

The TrajAir evaluation is deliberately *not* in this window: it is a separate
menu (:mod:`scripts.trajair_eval`) because it runs offline against a recorded
dataset rather than against a live simulation.
"""
from __future__ import annotations

from PyQt6.QtCore import QTimer
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox,
                             QDoubleSpinBox, QGridLayout, QGroupBox,
                             QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                             QMainWindow, QPlainTextEdit, QPushButton,
                             QStackedWidget, QTabWidget, QTableWidget,
                             QTableWidgetItem, QVBoxLayout, QWidget)

from bluesky.tools.aero import fpm, ft, kts
from scripts.skynnexius import adsb as adsb_mod
from scripts.skynnexius import config as cfg

from .bridge import BlueSkyBridge
from .speech import Speaker

#: Refresh interval of the widgets [ms].
REFRESH_INTERVAL = 500

#: Human-readable names of the three operating modes.
MODE_LABELS = {
    cfg.MODE_STAFF: 'Airport staff',
    cfg.MODE_PILOT: 'Pilot',
    cfg.MODE_ADVISORY: 'Automated advisory',
}


class PortalWindow(QMainWindow):
    """Main window of the SkyNexius operator portal."""

    def __init__(self, bridge: BlueSkyBridge) -> None:
        super().__init__()
        self.bridge = bridge

        # Latest state received from the simulation
        self.traffic_data: dict = {}
        self.weather_data: dict = {}
        self.radio_data: dict = {}
        self.sequence_data: dict = {}
        self.adsb_data: dict = {}
        self.sim_data: tuple = ()

        # Operating mode and the advisory audio (with a mute toggle)
        self.mode = cfg.OPERATING_MODE
        self._last_advisory = ''
        self._last_broadcast = ''
        self.speaker = Speaker(self)

        self.setWindowTitle(f'SkyNexius portal - {cfg.airport()}')
        self.resize(1120, 820)

        tabs = QTabWidget()
        tabs.addTab(self._build_traffic_tab(), 'Traffic')
        tabs.addTab(self._build_weather_tab(), 'Weather')
        tabs.addTab(self._build_radio_tab(), 'Radio')
        tabs.addTab(self._build_algorithm_tab(), 'Algorithm')
        tabs.addTab(self._build_console_tab(), 'Console')
        tabs.addTab(self._build_data_tab(), 'Data')
        tabs.addTab(self._build_modes_tab(), 'Modes')
        self.setCentralWidget(tabs)

        self.connection_label = QLabel('not connected')
        self.statusBar().addWidget(self.connection_label)
        self.mode_label = QLabel(f'mode {self.mode}')
        self.statusBar().addPermanentWidget(self.mode_label)

        # Bridge signals
        bridge.acdata.connect(lambda data: setattr(self, 'traffic_data', data))
        bridge.weather.connect(lambda data: setattr(self, 'weather_data', data))
        bridge.radio.connect(lambda data: setattr(self, 'radio_data', data))
        bridge.sequence.connect(lambda data: setattr(self, 'sequence_data', data))
        bridge.adsb.connect(lambda data: setattr(self, 'adsb_data', data))
        bridge.siminfo.connect(lambda data: setattr(self, 'sim_data', data))
        bridge.echo.connect(self.append_echo)
        bridge.connected.connect(self._on_connected)

        self.refresh_timer = QTimer(self)
        self.refresh_timer.timeout.connect(self.refresh)
        self.refresh_timer.start(REFRESH_INTERVAL)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    @staticmethod
    def _table(headers: list[str]) -> QTableWidget:
        table = QTableWidget(0, len(headers))
        table.setHorizontalHeaderLabels(headers)
        header = table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setStretchLastSection(False)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows)
        table.verticalHeader().setVisible(False)
        return table

    @staticmethod
    def _spin(low: float, high: float, value: float,
              decimals: int = 0) -> QDoubleSpinBox:
        spin = QDoubleSpinBox()
        spin.setRange(low, high)
        spin.setDecimals(decimals)
        spin.setValue(value)
        return spin

    @staticmethod
    def _fill(table: QTableWidget, rows: list[list[str]],
              colors: dict[int, QColor] | None = None) -> None:
        table.setUpdatesEnabled(False)
        table.setRowCount(len(rows))
        for index, row in enumerate(rows):
            for column, text in enumerate(row):
                item = QTableWidgetItem(text)
                if colors and index in colors:
                    item.setForeground(colors[index])
                table.setItem(index, column, item)
        table.setUpdatesEnabled(True)

    def _on_connected(self, connected: bool) -> None:
        self.connection_label.setText(
            'connected to simulation' if connected else 'not connected')
        self.console_log.appendPlainText(
            '[portal] connected to BlueSky' if connected
            else '[portal] connection lost')

    def refresh(self) -> None:
        """Periodically copy the received state into the widgets."""
        self._refresh_traffic()
        self._refresh_weather()
        self._refresh_radio()
        self._refresh_sequence()
        self._refresh_data()
        self._refresh_modes()
        self._refresh_status()

    # ------------------------------------------------------------------
    # Traffic tab
    # ------------------------------------------------------------------
    def _build_traffic_tab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)
        self.traffic_table = self._table(
            ['Callsign', 'Latitude', 'Longitude', 'Altitude [ft]', 'CAS [kt]',
             'Track [deg]', 'VS [fpm]'])
        layout.addWidget(self.traffic_table)
        self.traffic_summary = QLabel('no traffic data')
        layout.addWidget(self.traffic_summary)
        return widget

    def _refresh_traffic(self) -> None:
        data = self.traffic_data
        callsigns = list(data.get('id', []))
        if not callsigns:
            self._fill(self.traffic_table, [])
            self.traffic_summary.setText('no traffic')
            return

        lat, lon, alt = data['lat'], data['lon'], data['alt']
        cas, trk, vs = data['cas'], data['trk'], data['vs']
        inconf = data.get('inconf', [False] * len(callsigns))
        colors = {index: QColor('red')
                  for index, flag in enumerate(inconf) if flag}

        rows = [[f'{callsigns[i]}', f'{lat[i]:.4f}', f'{lon[i]:.4f}',
                 f'{alt[i] / ft:.0f}', f'{cas[i] / kts:.0f}',
                 f'{trk[i]:.0f}', f'{vs[i] / fpm:.0f}']
                for i in range(len(callsigns))]
        self._fill(self.traffic_table, rows, colors)
        self.traffic_summary.setText(
            f'{len(callsigns)} aircraft, {len(colors)} in conflict')

        # Keep the aircraft selectors of the Algorithm and Modes tabs in sync
        # without disturbing the operator's current selection
        for combo in (self.acid_combo, self.pilot_combo):
            current = combo.currentText()
            existing = [combo.itemText(index)
                        for index in range(combo.count())]
            if existing == callsigns:
                continue
            combo.blockSignals(True)
            combo.clear()
            combo.addItems(callsigns)
            if current in callsigns:
                combo.setCurrentText(current)
            combo.blockSignals(False)

    # ------------------------------------------------------------------
    # Weather tab
    # ------------------------------------------------------------------
    def _build_weather_tab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)

        controls = QGroupBox('Environment controls')
        grid = QGridLayout(controls)
        self.wx_dir = self._spin(0, 359, 270)
        self.wx_speed = self._spin(0, 99, 12)
        self.wx_gust = self._spin(0, 99, 0)
        self.wx_visibility = self._spin(50, 9999, 9999)
        self.wx_ceiling = self._spin(0, 25000, 3500)
        self.wx_qnh = self._spin(950, 1050, 1013)
        self.wx_temperature = self._spin(-40, 50, 12)

        fields = (('Wind direction [deg]', self.wx_dir),
                  ('Wind speed [kt]', self.wx_speed),
                  ('Wind gust [kt]', self.wx_gust),
                  ('Visibility [m]', self.wx_visibility),
                  ('Ceiling [ft]', self.wx_ceiling),
                  ('QNH [hPa]', self.wx_qnh),
                  ('Temperature [C]', self.wx_temperature))
        for row, (label, spin) in enumerate(fields):
            grid.addWidget(QLabel(label), row, 0)
            grid.addWidget(spin, row, 1)
        layout.addWidget(controls)

        buttons = QHBoxLayout()
        apply_button = QPushButton('Apply to simulation')
        apply_button.clicked.connect(self._apply_weather)
        default_button = QPushButton('Restore defaults')
        default_button.clicked.connect(self._reset_weather_inputs)
        buttons.addWidget(apply_button)
        buttons.addWidget(default_button)
        buttons.addStretch(1)
        layout.addLayout(buttons)

        self.metar_label = QLabel('no weather data received yet')
        self.metar_label.setWordWrap(True)
        layout.addWidget(self.metar_label)
        layout.addStretch(1)

        self._weather_synced = False
        return widget

    def _apply_weather(self) -> None:
        """Send the weather controls to the simulation as stack commands."""
        self.bridge.send(f'WX WIND {self.wx_dir.value():.0f} '
                         f'{self.wx_speed.value():.0f} '
                         f'{self.wx_gust.value():.0f}')
        self.bridge.send(f'WX VIS {self.wx_visibility.value():.0f}')
        self.bridge.send(f'WX CEIL {self.wx_ceiling.value():.0f}')
        self.bridge.send(f'WX QNH {self.wx_qnh.value():.0f}')
        self.bridge.send(f'WX TEMP {self.wx_temperature.value():.0f}')
        self.console_log.appendPlainText('[portal] weather update sent to BlueSky')

    def _reset_weather_inputs(self) -> None:
        """Restore the default conditions in the controls."""
        self.wx_dir.setValue(270)
        self.wx_speed.setValue(12)
        self.wx_gust.setValue(0)
        self.wx_visibility.setValue(9999)
        self.wx_ceiling.setValue(3500)
        self.wx_qnh.setValue(1013)
        self.wx_temperature.setValue(12)

    def _refresh_weather(self) -> None:
        data = self.weather_data
        if not data:
            return
        lvp = 'active' if data['lvp'] else 'inactive'
        limit = 'exceeded' if data['wind_limiting'] else 'within limits'
        self.metar_label.setText(
            f"{data['metar']}\n"
            f"Runway {data['runway']} in use - headwind "
            f"{data['headwind']:.0f} kt, crosswind {data['crosswind']:.0f} kt\n"
            f"Category {data['category']} - LVP {lvp} - crosswind {limit}")

        # Adopt the simulation values once, so the operator starts from reality
        if not self._weather_synced:
            self._weather_synced = True
            self.wx_dir.setValue(data['wind_dir'])
            self.wx_speed.setValue(data['wind_speed'])
            self.wx_gust.setValue(data['wind_gust'])
            self.wx_visibility.setValue(data['visibility'])
            self.wx_ceiling.setValue(data['ceiling'])
            self.wx_qnh.setValue(data['qnh'])
            self.wx_temperature.setValue(data['temperature'])

    # ------------------------------------------------------------------
    # Radio tab
    # ------------------------------------------------------------------
    def _build_radio_tab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)

        controls = QHBoxLayout()
        controls.addWidget(QLabel('Channel'))
        self.radio_channel = QComboBox()
        self.radio_channel.addItems(list(cfg.frequencies()))
        controls.addWidget(self.radio_channel)
        self.frequency_label = QLabel('-')
        controls.addWidget(self.frequency_label)

        self.radio_input = QLineEdit()
        self.radio_input.setPlaceholderText('message to transmit')
        self.radio_input.returnPressed.connect(self._transmit)
        send_button = QPushButton('Transmit')
        send_button.clicked.connect(self._transmit)
        controls.addWidget(self.radio_input, 1)
        controls.addWidget(send_button)
        layout.addLayout(controls)

        self.radio_log = QPlainTextEdit()
        self.radio_log.setReadOnly(True)
        layout.addWidget(self.radio_log, 1)

        # Automated UNICOM status: one brief informational reply per request.
        self.unicom_label = QLabel('automated advisory: unknown')
        self.unicom_label.setWordWrap(True)
        layout.addWidget(self.unicom_label)

        self._radio_last_count = 0
        return widget

    def _transmit(self) -> None:
        """Transmit the typed message on the selected channel.

        The single word ``advisory`` is the demonstration trigger for the
        automated UNICOM: it asks the ground station for one brief informational
        reply instead of keying the microphone. The Modes tab offers a mic-click
        button as the recommended trigger, because "advisory" also appears in
        ordinary calls such as "traffic advisory".
        """
        text = self.radio_input.text().strip()
        if not text:
            return
        if text.lower() == 'advisory':
            self._request_advisory()
            self.radio_input.clear()
            return
        channel = self.radio_channel.currentText()
        self.bridge.send(f'CTAF {channel} {text}')
        self.console_log.appendPlainText(f'[portal] CTAF {channel} {text}')
        self.radio_input.clear()

    def _refresh_radio(self) -> None:
        data = self.radio_data
        if not data:
            return
        channel = self.radio_channel.currentText()
        frequency = data.get('frequencies', {}).get(channel, '-')
        self.frequency_label.setText(
            f"{frequency} MHz - ATIS information {data.get('atis_letter', 'A')}")

        count = data.get('count', 0)
        if count != self._radio_last_count:
            self._radio_last_count = count
            lines = [f"{tx['clock']} [{tx['channel']}] {tx['sender']}: "
                     f"{tx['text']}" for tx in data.get('transcript', [])]
            self.radio_log.setPlainText('\n'.join(lines))
            scroll = self.radio_log.verticalScrollBar()
            scroll.setValue(scroll.maximum())

        unicom = data.get('unicom', {})
        if unicom:
            last = unicom.get('last') or {}
            compliance = ''
            if last:
                compliance = (f" - last broadcast "
                              f"{'compliant' if last.get('ok') else 'NOT compliant'}"
                              f" ({last.get('words', 0)} words, "
                              f"{last.get('seconds', 0)} s)")
            self.unicom_label.setText(
                f"automated advisory {'on' if unicom.get('enabled') else 'off'}"
                f" - {unicom.get('replies', 0)} replies, "
                f"{unicom.get('refused', 0)} refused{compliance}")

    # ------------------------------------------------------------------
    # Algorithm tab (arrival sequencing)
    # ------------------------------------------------------------------
    def _build_algorithm_tab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)

        algorithm_row = QHBoxLayout()
        algorithm_row.addWidget(QLabel('Sequencing algorithm'))
        self.algorithm_combo = QComboBox()
        self.algorithm_combo.addItems(['FCFS', 'RULES'])
        algorithm_row.addWidget(self.algorithm_combo)
        apply_algorithm = QPushButton('Apply (resets the run)')
        apply_algorithm.clicked.connect(self._apply_algorithm)
        algorithm_row.addWidget(apply_algorithm)
        algorithm_row.addStretch(1)
        layout.addLayout(algorithm_row)

        controls = QHBoxLayout()
        # The aircraft selector lives here now that the apron tab is gone; the
        # traffic refresh keeps it in step with the simulation.
        self.acid_combo = QComboBox()
        controls.addWidget(QLabel('Aircraft'))
        controls.addWidget(self.acid_combo)
        join_button = QPushButton('Join queue (selected aircraft)')
        join_button.clicked.connect(self._join_queue)
        release_button = QPushButton('Release first')
        release_button.clicked.connect(self._release_first)
        controls.addWidget(join_button)
        controls.addWidget(release_button)
        controls.addStretch(1)
        layout.addLayout(controls)

        self.sequence_table = self._table(
            ['#', 'Callsign', 'Wake', 'ETA [s]', 'Slot [s]', 'Delay [s]',
             'State'])
        layout.addWidget(self.sequence_table, 1)

        self.sequence_label = QLabel('no sequence data')
        self.sequence_label.setWordWrap(True)
        layout.addWidget(self.sequence_label)

        metrics_box = QGroupBox('Arrival run metrics')
        metrics_layout = QGridLayout(metrics_box)
        self.metric_labels: dict[str, QLabel] = {}
        fields = (('landed', 'Landed'), ('avg_delay_s', 'Average delay [s]'),
                  ('p95_delay_s', '95th percentile delay [s]'),
                  ('max_delay_s', 'Maximum delay [s]'),
                  ('holding_s', 'Total holding time [s]'),
                  ('fuel_holding_kg', 'Holding fuel [kg]'),
                  ('sequence_changes', 'Sequence changes'),
                  ('violations', 'Separation violations'),
                  ('uncleared', 'Landed without clearance'),
                  ('processing_ms', 'Sequencing time [ms]'))
        for index, (key, text) in enumerate(fields):
            row, column = divmod(index, 3)
            metrics_layout.addWidget(QLabel(text), row * 2, column)
            value = QLabel('-')
            self.metric_labels[key] = value
            metrics_layout.addWidget(value, row * 2 + 1, column)
        layout.addWidget(metrics_box)

        info = QLabel('FCFS serves arrivals in the order in which they enter '
                      'the sequencing area. RULES lets each aircraft decide with '
                      'IF-THEN rules (hold, slow down, go around, declared '
                      'priority). In both cases a slot is the later of the '
                      'aircraft ETA and the wake-separation requirement with the '
                      'aircraft landing in front of it.')
        info.setWordWrap(True)
        layout.addWidget(info)
        return widget

    def _apply_algorithm(self) -> None:
        """Switch the simulation to the selected sequencing algorithm."""
        name = self.algorithm_combo.currentText()
        self.bridge.send(f'ALGO {name}')
        self.console_log.appendPlainText(f'[portal] ALGO {name}')

    def _join_queue(self) -> None:
        acid = self.acid_combo.currentText()
        if acid:
            self.bridge.send(f'JOINQ {acid}')

    def _release_first(self) -> None:
        queue = self.sequence_data.get('queue', [])
        if queue:
            self.bridge.send(f"RELEASE {queue[0]['acid']}")

    def _refresh_sequence(self) -> None:
        data = self.sequence_data
        if not data:
            return
        rows = [[f'{index}', slot['acid'], slot['wake'],
                 f"{slot['eta']:.0f}", f"{slot['slot_time']:.0f}",
                 f"{slot['delay']:.0f}", slot.get('state', '-')]
                for index, slot in enumerate(data.get('queue', []), start=1)]
        self._fill(self.sequence_table, rows)

        landed = ', '.join(f"{item['acid']}@{item['landing_time']:.0f}s"
                           for item in data.get('landed', [])) or '-'
        self.sequence_label.setText(
            f"[{data.get('algorithm', 'FCFS')}] runway "
            f"{data.get('runway', '-')} - {len(rows)} in the arrival "
            f"queue - runway free at {data.get('next_free', 0):.0f} s - last "
            f"wake {data.get('last_wake', '-')} - landed: {landed}")

        metrics = data.get('metrics', {})
        for key, label in self.metric_labels.items():
            value = metrics.get(key)
            if value is None:
                label.setText('-')
            elif key == 'processing_ms':
                label.setText(f'{value:.2f}')
            else:
                label.setText(f'{value:.0f}')

    # ------------------------------------------------------------------
    # Console tab
    # ------------------------------------------------------------------
    def _build_console_tab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)

        self.console_log = QPlainTextEdit()
        self.console_log.setReadOnly(True)
        layout.addWidget(self.console_log, 1)

        row = QHBoxLayout()
        row.addWidget(QLabel('Stack command'))
        self.console_input = QLineEdit()
        self.console_input.setPlaceholderText(
            'e.g. WX, SEQ, MODE PILOT, ADSB, UNICOM REQUEST')
        self.console_input.returnPressed.connect(self._send_command)
        send_button = QPushButton('Send')
        send_button.clicked.connect(self._send_command)
        row.addWidget(self.console_input, 1)
        row.addWidget(send_button)
        layout.addLayout(row)
        return widget

    def _send_command(self) -> None:
        command = self.console_input.text().strip()
        if not command:
            return
        self.bridge.send(command)
        self.console_log.appendPlainText(f'> {command}')
        self.console_input.clear()

    def append_echo(self, text: str) -> None:
        """Append console output coming from the simulation."""
        self.console_log.appendPlainText(f'[BlueSky] {text}')

    # ------------------------------------------------------------------
    # Data tab (ADS-B traffic source)
    # ------------------------------------------------------------------
    def _build_data_tab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)

        source_row = QHBoxLayout()
        source_row.addWidget(QLabel('Traffic source'))
        self.source_combo = QComboBox()
        self.source_combo.addItems(['Simulated scenario',
                                    'Recorded ADS-B trace',
                                    'Live ADS-B (OpenSky)'])
        source_row.addWidget(self.source_combo)
        source_row.addStretch(1)
        layout.addLayout(source_row)

        note = QLabel(
            'The simulated scenario uses the generated arrival traffic. A '
            'recorded trace replays a CSV from scripts/data/adsb through the '
            'ADSB command. Live ADS-B seeds real OpenSky traffic around the '
            'field. Switching sources does not reset the simulation.')
        note.setWordWrap(True)
        layout.addWidget(note)

        layout.addWidget(QLabel('Recorded traces'))
        self.trace_table = self._table(
            ['File', 'Rows', 'Aircraft', 'Duration [s]', 'Size [kB]'])
        self.trace_table.itemSelectionChanged.connect(self._preview_trace)
        layout.addWidget(self.trace_table, 1)

        buttons = QHBoxLayout()
        refresh_button = QPushButton('Refresh list')
        refresh_button.clicked.connect(self._refresh_trace_list)
        use_button = QPushButton('Use selected trace')
        use_button.clicked.connect(self._use_trace)
        live_button = QPushButton('Start live ADS-B')
        live_button.clicked.connect(self._start_live)
        sim_button = QPushButton('Return to simulation')
        sim_button.clicked.connect(self._return_to_simulation)
        buttons.addWidget(refresh_button)
        buttons.addWidget(use_button)
        buttons.addWidget(live_button)
        buttons.addWidget(sim_button)
        buttons.addStretch(1)
        layout.addLayout(buttons)

        preview_box = QGroupBox('Preview of the selected trace')
        preview_layout = QVBoxLayout(preview_box)
        self.trace_preview = QPlainTextEdit()
        self.trace_preview.setReadOnly(True)
        self.trace_preview.setMaximumHeight(140)
        preview_layout.addWidget(self.trace_preview)
        layout.addWidget(preview_box)

        self.adsb_status = QLabel('ADS-B source: no data received yet')
        self.adsb_status.setWordWrap(True)
        layout.addWidget(self.adsb_status)

        #: The traces listed in the table, in the same order as the rows.
        self.traces: list[dict] = []
        self._refresh_trace_list()
        return widget

    def _refresh_trace_list(self) -> None:
        """List the trace files in scripts/data/adsb."""
        self.traces = adsb_mod.list_traces()
        rows = []
        for trace in self.traces:
            if trace.get('ok'):
                rows.append([trace['name'], f"{trace['rows']}",
                             f"{trace['aircraft']}",
                             f"{trace['duration_s']:.0f}",
                             f"{trace['size_kb']:.1f}"])
            else:
                rows.append([trace['name'], 'unreadable', '-', '-', '-'])
        self._fill(self.trace_table, rows)
        if not rows:
            self.trace_preview.setPlainText(
                'No traces found. Record one with the ADSB command or drop a '
                'CSV into scripts/data/adsb.')

    def _selected_trace(self) -> dict | None:
        """The trace highlighted in the browser, if any."""
        row = self.trace_table.currentRow()
        if 0 <= row < len(self.traces):
            return self.traces[row]
        return None

    def _preview_trace(self) -> None:
        """Show the first rows of the highlighted trace."""
        trace = self._selected_trace()
        if not trace or not trace.get('ok'):
            return
        try:
            rows = adsb_mod.load_trace(trace['path'])
        except (OSError, ValueError, KeyError) as error:
            self.trace_preview.setPlainText(
                f'could not read {trace["name"]}: {error}')
            return
        lines = ['time_s  callsign  lat  lon  alt_ft  gs_kt  trk_deg']
        for row in rows[:12]:
            lines.append(
                f"{row.get('time_s', 0):>7.1f}  {str(row.get('callsign', '-')):<8}"
                f"{row.get('lat', 0):>10.4f}  {row.get('lon', 0):>10.4f}"
                f"  {row.get('alt_ft', 0):>7.0f}  {row.get('gs_kt', 0):>5.0f}"
                f"  {row.get('trk_deg', 0):>5.0f}")
        self.trace_preview.setPlainText('\n'.join(lines))

    def _use_trace(self) -> None:
        """Replay the highlighted trace through the ADSB command."""
        trace = self._selected_trace()
        if not trace or not trace.get('ok'):
            self.console_log.appendPlainText('[portal] no usable trace selected')
            return
        self.bridge.send(f"ADSB REPLAY {trace['path']}")
        self.console_log.appendPlainText(f"[portal] ADSB REPLAY {trace['name']}")

    def _start_live(self) -> None:
        self.bridge.send('ADSB LIVE')
        self.console_log.appendPlainText('[portal] ADSB LIVE')

    def _return_to_simulation(self) -> None:
        self.bridge.send('ADSB OFF')
        self.console_log.appendPlainText('[portal] ADSB OFF')

    def _refresh_data(self) -> None:
        data = self.adsb_data
        if not data:
            return
        self.adsb_status.setText(
            f"ADS-B source: {data.get('mode', '-')} "
            f"({data.get('source', '-')}) - {data.get('created', 0)} aircraft "
            f"seeded, {data.get('aircraft', 0)} in the trace, "
            f"{data.get('errors', 0)} errors")

    # ------------------------------------------------------------------
    # Modes tab (airport staff / pilot / automated advisory)
    # ------------------------------------------------------------------
    def _build_modes_tab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)

        row = QHBoxLayout()
        row.addWidget(QLabel('Operating mode'))
        self.mode_combo = QComboBox()
        self.mode_combo.addItems([MODE_LABELS[name] for name in cfg.MODES])
        self.mode_combo.currentIndexChanged.connect(self._select_mode)
        row.addWidget(self.mode_combo)
        self.mode_status = QLabel('')
        self.mode_status.setWordWrap(True)
        row.addWidget(self.mode_status, 1)
        self.mute_check = QCheckBox('Mute advisory audio')
        self.mute_check.toggled.connect(self._set_muted)
        row.addWidget(self.mute_check)
        layout.addLayout(row)

        self.mode_pages = QStackedWidget()
        self.mode_pages.addWidget(self._build_staff_page())
        self.mode_pages.addWidget(self._build_pilot_page())
        self.mode_pages.addWidget(self._build_advisory_page())
        layout.addWidget(self.mode_pages, 1)
        return widget

    def _build_staff_page(self) -> QWidget:
        """Airport staff: a tower's awareness, without any authority."""
        page = QWidget()
        layout = QVBoxLayout(page)

        banner = QLabel(
            'Read-only: this view has the awareness of a tower without the '
            'authority. Nothing here clears an aircraft to land. At a '
            'non-towered field the pilot in command decides, and the sequence '
            'is agreed on the CTAF.')
        banner.setWordWrap(True)
        layout.addWidget(banner)

        layout.addWidget(QLabel('Predicted landing order'))
        self.staff_table = self._table(
            ['#', 'Callsign', 'Type', 'Leg', 'Distance [nm]',
             'Predicted #', 'Gap [s]'])
        layout.addWidget(self.staff_table, 1)

        layout.addWidget(QLabel('Order-breakdown warnings'))
        self.staff_warnings = QPlainTextEdit()
        self.staff_warnings.setReadOnly(True)
        self.staff_warnings.setMaximumHeight(110)
        layout.addWidget(self.staff_warnings)

        layout.addWidget(QLabel('Radio-only tracks (heard, not seen on ADS-B)'))
        self.ghost_table = self._table(
            ['Callsign', 'Leg', 'Distance [nm]', 'Age [s]'])
        layout.addWidget(self.ghost_table, 1)
        return page

    def _build_pilot_page(self) -> QWidget:
        """Pilot: advice and warnings for the selected aircraft."""
        page = QWidget()
        layout = QVBoxLayout(page)

        row = QHBoxLayout()
        row.addWidget(QLabel('Own ship'))
        self.pilot_combo = QComboBox()
        row.addWidget(self.pilot_combo)
        row.addStretch(1)
        layout.addLayout(row)

        self.advisory_card = QLabel('no advisory yet')
        self.advisory_card.setWordWrap(True)
        self.advisory_card.setStyleSheet('font-size: 15px; padding: 8px;')
        layout.addWidget(self.advisory_card)

        self.advisory_reason = QLabel('')
        self.advisory_reason.setWordWrap(True)
        layout.addWidget(self.advisory_reason)

        layout.addWidget(QLabel('Nearby traffic in your picture'))
        self.belief_table = self._table(
            ['Callsign', 'Type', 'Leg', 'Distance [nm]', 'Source', 'Age [s]'])
        layout.addWidget(self.belief_table, 1)
        return page

    def _build_advisory_page(self) -> QWidget:
        """Automated advisory: one request, one short informational reply."""
        page = QWidget()
        layout = QVBoxLayout(page)

        row = QHBoxLayout()
        mic_button = QPushButton('Mic clicks (2) - request advisory')
        mic_button.clicked.connect(self._request_advisory)
        row.addWidget(mic_button)
        row.addStretch(1)
        layout.addLayout(row)

        self.broadcast_label = QLabel('no broadcast yet')
        self.broadcast_label.setWordWrap(True)
        layout.addWidget(self.broadcast_label)

        self.compliance_label = QLabel('')
        self.compliance_label.setWordWrap(True)
        layout.addWidget(self.compliance_label)

        self.advisory_log = QPlainTextEdit()
        self.advisory_log.setReadOnly(True)
        self.advisory_log.setMaximumHeight(120)
        layout.addWidget(self.advisory_log)

        note = QLabel(
            'Scope: one request, one brief informational reply. 47 CFR 87.219 '
            'caps the transmission at one minute; 87.213(c) keeps the content '
            'informational ("traffic: Bonanza straight-in, four miles"), never '
            'an instruction such as "you are number two". AC 90-66 asks pilots '
            'to keep the CTAF to safety-essential calls, so there is no '
            'back-and-forth. The trigger is two mic clicks, not the word '
            '"advisory", which occurs inside ordinary calls such as "traffic '
            'advisory" and would fire by accident.')
        note.setWordWrap(True)
        layout.addWidget(note)
        return page

    def _set_muted(self, muted: bool) -> None:
        """Mute or unmute the advisory audio."""
        self.speaker.set_muted(muted)
        self.mode_status.setText(self.speaker.status)

    def _select_mode(self, index: int) -> None:
        """Switch the operating mode and drive the simulation with it."""
        if index < 0 or index >= len(cfg.MODES):
            return
        name = cfg.MODES[index]
        self.mode = name
        self.mode_pages.setCurrentIndex(index)
        self.mode_label.setText(f'mode {name}')
        self.bridge.send(f'MODE {name}')
        self.console_log.appendPlainText(f'[portal] MODE {name}')

    def _request_advisory(self) -> None:
        """Ask the ground station for one brief informational broadcast."""
        self.bridge.send('UNICOM REQUEST')
        self.console_log.appendPlainText('[portal] UNICOM REQUEST')
        self.advisory_log.appendPlainText(
            '[portal] two mic clicks - automated advisory requested')

    def _say(self, text: str) -> None:
        """Speak a phrase once, honouring the mute toggle."""
        if not text or text == self._last_advisory:
            return
        self._last_advisory = text
        self.speaker.say(text)

    def _refresh_modes(self) -> None:
        """Fill the three role pages from the published sequence state."""
        data = self.sequence_data
        if not data:
            return

        # Follow the mode the simulation reports, without re-sending it
        mode = data.get('mode', self.mode)
        if mode in cfg.MODES and mode != self.mode:
            self.mode = mode
            index = cfg.MODES.index(mode)
            self.mode_combo.blockSignals(True)
            self.mode_combo.setCurrentIndex(index)
            self.mode_combo.blockSignals(False)
            self.mode_pages.setCurrentIndex(index)
            self.mode_label.setText(f'mode {mode}')

        advisories = data.get('advisories', [])
        self._refresh_staff(data, advisories)
        self._refresh_pilot(data, advisories)
        self._refresh_advisory_page()
        self.mode_status.setText(
            f"advisories {'on' if data.get('advisor_enabled') else 'off'}, "
            f"automated advisory "
            f"{'on' if data.get('unicom_enabled') else 'off'} - "
            f"{self.speaker.status}")

    def _refresh_staff(self, data: dict, advisories: list[dict]) -> None:
        """Fill the airport-staff view from the published pattern."""
        pattern = data.get('pattern', [])
        by_acid = {advisory.get('acid'): advisory for advisory in advisories}
        ordered = sorted(pattern,
                         key=lambda item: item.get('distance_nm') or 0.0)

        rows = []
        for position, item in enumerate(ordered, start=1):
            advisory = by_acid.get(item.get('acid')) or {}
            distance = item.get('distance_nm')
            gap = advisory.get('gap_s')
            rows.append([f'{position}', item.get('acid', ''),
                         item.get('type') or '-',
                         item.get('leg', '-'),
                         '-' if distance is None else f'{distance:.1f}',
                         '-' if not advisory else str(advisory.get('rank', '-')),
                         '-' if gap is None else f'{gap:.0f}'])
        self._fill(self.staff_table, rows)

        warnings = [f"{advisory.get('message', '')} "
                    f"({advisory.get('reason', '')})"
                    for advisory in advisories
                    if advisory.get('kind') == 'CONFLICT']
        if not pattern:
            warnings.append('no pattern published: the RULES algorithm '
                            'produces the predicted order')
        self.staff_warnings.setPlainText('\n'.join(warnings)
                                         if warnings else 'no warnings')

        ghosts = {}
        for contacts in (data.get('beliefs') or {}).values():
            for contact in contacts:
                if contact.get('source') == 'RADIO':
                    ghosts[contact.get('acid', '')] = contact
        self._fill(self.ghost_table,
                   [[ghost.get('acid', ''), ghost.get('leg') or '-',
                     '-' if ghost.get('distance_nm') is None
                     else f"{ghost['distance_nm']:.1f}",
                     f"{ghost.get('age_s', 0):.0f}"]
                    for ghost in ghosts.values()])

    def _refresh_pilot(self, data: dict, advisories: list[dict]) -> None:
        """Fill the pilot view for the selected aircraft."""
        acid = self.pilot_combo.currentText()
        advisory = next((entry for entry in reversed(advisories)
                         if entry.get('acid') == acid), None)
        if advisory is None:
            self.advisory_card.setText(
                f'{acid}: no advisory yet' if acid else 'no aircraft selected')
            self.advisory_reason.setText('')
        else:
            self.advisory_card.setText(advisory.get('message', ''))
            self.advisory_reason.setText(
                f"reason: {advisory.get('reason') or '-'} "
                f"(kind {advisory.get('kind', '-')}, "
                f"predicted gap {advisory.get('gap_s', '-')} s)")
            # The pilot hears the advisory as well as seeing it.
            self._say(advisory.get('message', ''))

        beliefs = (data.get('beliefs') or {}).get(acid, [])
        self._fill(self.belief_table,
                   [[contact.get('acid', ''),
                     contact.get('aircraft_type') or '-',
                     contact.get('leg') or '-',
                     '-' if contact.get('distance_nm') is None
                     else f"{contact['distance_nm']:.1f}",
                     contact.get('source', '-'),
                     f"{contact.get('age_s', 0):.0f}"]
                    for contact in beliefs])

    def _refresh_advisory_page(self) -> None:
        """Show the last automated broadcast and its compliance check."""
        unicom = (self.radio_data or {}).get('unicom') or {}
        last = unicom.get('last') or {}
        if not last:
            self.broadcast_label.setText('no broadcast yet')
            self.compliance_label.setText('')
            return

        text = last.get('text', '')
        if text and text != self._last_broadcast:
            self._last_broadcast = text
            self.advisory_log.appendPlainText(f'broadcast: {text}')
            # The demonstration plays it through the speaker as well.
            self.speaker.say(text)
        self.broadcast_label.setText(text)

        violations = last.get('violations') or []
        self.compliance_label.setText(
            f"compliant: {'yes' if last.get('ok') else 'no'} - "
            f"{last.get('words', 0)} words, about "
            f"{last.get('seconds', 0):.0f} s of the 60 s limit"
            + ('' if not violations else ' - ' + '; '.join(violations)))

    # ------------------------------------------------------------------
    # Status bar
    # ------------------------------------------------------------------
    def _refresh_status(self) -> None:
        data = self.sim_data
        if len(data) < 7:
            return
        speed, simdt, simt, utc, ntraf, state, scenario = data
        modes = ('INIT', 'HOLD', 'OPERATE', 'END')
        mode = modes[state] if isinstance(state, int) and state < len(modes) \
            else str(state)
        connection = 'connected' if self.bridge.is_connected else 'offline'
        self.connection_label.setText(
            f't={simt:8.1f}s  dt={simdt:.2f}  x{speed:.1f}  {utc}  {mode}  '
            f'aircraft={ntraf}  scenario={scenario}  [{connection}]')