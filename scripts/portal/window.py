"""PyQt6 portal window for the SkyNexius simulation layers.

The window shows the traffic picture and gives the operator control over the
weather, the radio, the apron and the arrival sequencing (algorithm choice,
arrival queue and run metrics). It runs as a separate process next to the
BlueSky QtGL application and talks to the same simulation node through
:class:`portal.bridge.BlueSkyBridge`.
"""
from __future__ import annotations

from PyQt6.QtCore import QTimer
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (QAbstractItemView, QComboBox, QDoubleSpinBox,
                             QGridLayout, QGroupBox, QHBoxLayout, QHeaderView,
                             QLabel, QLineEdit, QMainWindow, QPlainTextEdit,
                             QPushButton, QTabWidget, QTableWidget,
                             QTableWidgetItem, QVBoxLayout, QWidget)

from bluesky.tools.aero import fpm, ft, kts
from scripts.skynnexius import config as cfg
from scripts.skynnexius.config import SERVICE_VEHICLES, STAND_OFFSETS

from .bridge import BlueSkyBridge

#: Refresh interval of the widgets [ms].
REFRESH_INTERVAL = 500


class PortalWindow(QMainWindow):
    """Main window of the SkyNexius operator portal."""

    def __init__(self, bridge: BlueSkyBridge) -> None:
        super().__init__()
        self.bridge = bridge

        # Latest state received from the simulation
        self.traffic_data: dict = {}
        self.weather_data: dict = {}
        self.radio_data: dict = {}
        self.apron_data: dict = {}
        self.sequence_data: dict = {}
        self.sim_data: tuple = ()

        self.setWindowTitle(f'SkyNexius portal - {cfg.airport()}')
        self.resize(1000, 760)

        tabs = QTabWidget()
        tabs.addTab(self._build_traffic_tab(), 'Traffic')
        tabs.addTab(self._build_weather_tab(), 'Weather')
        tabs.addTab(self._build_radio_tab(), 'Radio')
        tabs.addTab(self._build_apron_tab(), 'Apron')
        tabs.addTab(self._build_algorithm_tab(), 'Algorithm')
        tabs.addTab(self._build_console_tab(), 'Console')
        self.setCentralWidget(tabs)

        self.connection_label = QLabel('not connected')
        self.statusBar().addWidget(self.connection_label)

        # Bridge signals
        bridge.acdata.connect(lambda data: setattr(self, 'traffic_data', data))
        bridge.weather.connect(lambda data: setattr(self, 'weather_data', data))
        bridge.radio.connect(lambda data: setattr(self, 'radio_data', data))
        bridge.apron.connect(lambda data: setattr(self, 'apron_data', data))
        bridge.sequence.connect(lambda data: setattr(self, 'sequence_data', data))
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
        self._refresh_apron()
        self._refresh_sequence()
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

        # Keep the aircraft selector of the apron/algorithm tabs in sync without
        # disturbing the operator's current selection
        current = self.acid_combo.currentText()
        existing = [self.acid_combo.itemText(index)
                    for index in range(self.acid_combo.count())]
        if existing != callsigns:
            self.acid_combo.blockSignals(True)
            self.acid_combo.clear()
            self.acid_combo.addItems(callsigns)
            if current in callsigns:
                self.acid_combo.setCurrentText(current)
            self.acid_combo.blockSignals(False)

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
        self._radio_last_count = 0
        return widget

    def _transmit(self) -> None:
        """Transmit the typed message on the selected channel."""
        text = self.radio_input.text().strip()
        if not text:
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

    # ------------------------------------------------------------------
    # Apron tab
    # ------------------------------------------------------------------
    def _build_apron_tab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)

        controls = QGroupBox('Apron actions')
        row = QHBoxLayout(controls)
        self.acid_combo = QComboBox()
        self.stand_combo = QComboBox()
        self.stand_combo.addItems(list(STAND_OFFSETS))
        self.type_combo = QComboBox()
        self.type_combo.addItems(['A320', 'B738', 'E190'])
        self.vehicle_combo = QComboBox()
        self.vehicle_combo.addItems(list(SERVICE_VEHICLES))

        row.addWidget(QLabel('Aircraft'))
        row.addWidget(self.acid_combo)
        row.addWidget(QLabel('Stand'))
        row.addWidget(self.stand_combo)
        row.addWidget(self.type_combo)

        spawn_button = QPushButton('Spawn')
        spawn_button.clicked.connect(self._spawn_aircraft)
        pushback_button = QPushButton('Request pushback')
        pushback_button.clicked.connect(self._request_pushback)
        approve_button = QPushButton('Clear pushback')
        approve_button.clicked.connect(self._approve_pushback)
        row.addWidget(spawn_button)
        row.addWidget(pushback_button)
        row.addWidget(approve_button)
        layout.addWidget(controls)

        vehicle_row = QHBoxLayout()
        vehicle_row.addWidget(QLabel('Vehicle'))
        vehicle_row.addWidget(self.vehicle_combo)
        dispatch_button = QPushButton('Dispatch to stand')
        dispatch_button.clicked.connect(self._dispatch_vehicle)
        vehicle_row.addWidget(dispatch_button)
        vehicle_row.addStretch(1)
        layout.addLayout(vehicle_row)

        tables = QHBoxLayout()
        left = QVBoxLayout()
        left.addWidget(QLabel('Stands'))
        self.stand_table = self._table(['Stand', 'Occupant', 'Status'])
        left.addWidget(self.stand_table)
        right = QVBoxLayout()
        right.addWidget(QLabel('Ground vehicles'))
        self.vehicle_table = self._table(
            ['Vehicle', 'Type', 'Stand', 'Remaining [s]'])
        right.addWidget(self.vehicle_table)
        tables.addLayout(left)
        tables.addLayout(right)
        layout.addLayout(tables, 1)

        self.apron_queue_label = QLabel('pushback queue: -')
        layout.addWidget(self.apron_queue_label)
        return widget

    def _spawn_aircraft(self) -> None:
        self.bridge.send(f'SPAWN {self.stand_combo.currentText()} '
                         f'{self.type_combo.currentText()}')

    def _request_pushback(self) -> None:
        acid = self.acid_combo.currentText()
        if acid:
            self.bridge.send(f'PUSHBACK {acid}')

    def _approve_pushback(self) -> None:
        acid = self.acid_combo.currentText()
        if acid:
            self.bridge.send(f'APPROVE {acid}')

    def _dispatch_vehicle(self) -> None:
        self.bridge.send(f'VEHICLE {self.vehicle_combo.currentText()} '
                         f'{self.stand_combo.currentText()}')

    def _refresh_apron(self) -> None:
        data = self.apron_data
        if not data:
            return
        self._fill(self.stand_table,
                   [[stand['name'], stand['occupant'] or '-', stand['status']]
                    for stand in data.get('stands', [])])
        self._fill(self.vehicle_table,
                   [[vehicle['vid'], vehicle['kind'], vehicle['stand'],
                     f"{vehicle['remaining']:.0f}"]
                    for vehicle in data.get('vehicles', [])])

        queue = data.get('queue', [])
        pushing = data.get('pushing', {})
        pushing_text = ', '.join(f'{acid} {remaining:.0f}s'
                                 for acid, remaining in pushing.items())
        self.apron_queue_label.setText(
            f"pushback queue: {', '.join(queue) if queue else '-'} | "
            f"pushing: {pushing_text or '-'}")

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
        self.console_input.setPlaceholderText('e.g. WX, SEQ, APRON, POS SKY01')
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