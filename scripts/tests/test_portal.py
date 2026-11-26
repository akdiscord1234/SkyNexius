"""Headless UI test: portal widgets and buttons without a running simulation.

Run from the repository root with:  python scripts/FCFS/tests/test_portal.py
"""
import os
import sys
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

VERSION_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(VERSION_ROOT.parent))

import numpy as np

import bluesky as bs

bs.init(mode='client', workdir=str(VERSION_ROOT))

from PyQt6.QtWidgets import QApplication                       # noqa: E402
from bluesky.stack.stackbase import Stack                      # noqa: E402
from scripts.portal.bridge import BlueSkyBridge           # noqa: E402
from scripts.portal.window import PortalWindow            # noqa: E402

ok = True


def check(label, cond, detail=''):
    global ok
    ok = ok and bool(cond)
    print(f'{"PASS" if cond else "FAIL"}  {label} {detail}')


def sent():
    commands = [command for command, _ in Stack.cmdstack]
    Stack.clear()
    return commands


app = QApplication([])
bridge = BlueSkyBridge()
window = PortalWindow(bridge)
Stack.clear()       # drop the start-up ECHO queued by clientstack.init()

# ------------------------------------------------------------ traffic tab
window.traffic_data = {
    'id': ['SKY01', 'SKY02'],
    'lat': np.array([39.96, 40.06]),
    'lon': np.array([-75.24, -75.14]),
    'alt': np.array([914.4, 1828.8]),      # 3000 ft, 6000 ft
    'cas': np.array([102.9, 128.6]),       # 200 kt, 250 kt
    'trk': np.array([167.0, 90.0]),
    'vs': np.array([0.0, 5.08]),
    'inconf': [False, True],
}
window.refresh()
check('traffic rows rendered', window.traffic_table.rowCount() == 2)
check('traffic cell content',
      window.traffic_table.item(0, 0).text() == 'SKY01'
      and window.traffic_table.item(0, 3).text() == '3000',
      f"-> {window.traffic_table.item(0, 3).text()}")
check('conflict highlighted',
      window.traffic_table.item(1, 0).foreground().color().name() == '#ff0000')
check('aircraft selector filled', window.acid_combo.count() == 2)

# ------------------------------------------------------------ weather tab
window.weather_data = {
    'airport': 'N57', 'metar': 'N57 221250Z 17020G30KT 3000 BKN008 12/06 Q1013',
    'wind_dir': 170, 'wind_speed': 20, 'wind_gust': 30, 'visibility': 3000,
    'ceiling': 800, 'temperature': 12, 'dewpoint': 6, 'qnh': 1013,
    'runway': '24', 'headwind': 11.0, 'crosswind': 16.6, 'category': 'IFR',
    'lvp': False, 'wind_limiting': False,
}
window.refresh()
check('metar displayed', 'N57 221250Z' in window.metar_label.text())
check('runway displayed', 'Runway 24' in window.metar_label.text())
check('controls synced once', window.wx_dir.value() == 170)

# -------------------------------------------------------------- apron tab
window.apron_data = {
    'stands': [{'name': 'A01', 'occupant': 'SKY01', 'status': 'OCCUPIED'},
               {'name': 'A02', 'occupant': '', 'status': 'FREE'}],
    'vehicles': [{'vid': 'FUE01', 'kind': 'FUEL', 'stand': 'A01',
                  'remaining': 42.0, 'total': 900.0, 'status': 'SERVICING'}],
    'queue': ['SKY02'], 'pushing': {'SKY01': 40.0}, 'occupied': 1, 'free': 11,
}
window.refresh()
check('stand rows rendered', window.stand_table.rowCount() == 2)
check('vehicle rows rendered', window.vehicle_table.rowCount() == 1)
check('pushback queue displayed', 'SKY02' in window.apron_queue_label.text())

# --------------------------------------------------------------- FCFS tab
window.sequence_data = {
    'runway': '27R', 'next_free': 120.0, 'last_wake': 'H', 'total_delay': 360.0,
    'queue': [{'acid': 'SNX03', 'wake': 'M', 'eta': 300.0, 'joined': 0.0,
               'slot_time': 420.0, 'delay': 120.0, 'state': 'METERING'},
              {'acid': 'SNX04', 'wake': 'H', 'eta': 360.0, 'joined': 5.0,
               'slot_time': 540.0, 'delay': 180.0, 'state': 'HOLDING'}],
    'landed': [{'acid': 'SNX01', 'landing_time': 120.0, 'delay': 30.0}],
    'metrics': {'landed': 1, 'queued': 2, 'avg_delay_s': 30.0,
                'p95_delay_s': 30.0, 'max_delay_s': 30.0, 'assigned_s': 20.0,
                'holding_s': 45.0, 'fuel_total_kg': 800.0,
                'fuel_holding_kg': 120.0, 'sequence_changes': 0,
                'violations': 0, 'uncleared': 0, 'early_s': 2.0,
                'processing_ms': 0.0123},
}
window.refresh()
check('sequence rows rendered', window.sequence_table.rowCount() == 2)
check('sequence columns', window.sequence_table.columnCount() == 7)
check('sequence summary', '27R' in window.sequence_label.text()
      and 'landed' in window.sequence_label.text())
check('algorithm shown in the summary',
      '[FCFS]' in window.sequence_label.text(),
      f"-> {window.sequence_label.text()[:40]}")
check('metrics displayed',
      window.metric_labels['avg_delay_s'].text() == '30'
      and window.metric_labels['holding_s'].text() == '45'
      and window.metric_labels['processing_ms'].text() == '0.01',
      f"-> avg {window.metric_labels['avg_delay_s'].text()}, "
      f"proc {window.metric_labels['processing_ms'].text()}")

# ------------------------------------------------------------- radio tab
window.radio_data = {
    'frequencies': {'CTAF': '122.800', 'GND': '121.900',
                    'TWR': '118.500', 'ATIS': '133.400'},
    'atis_letter': 'B', 'count': 1,
    'transcript': [{'clock': '12:00:00', 'sender': 'SKY01', 'channel': 'GND',
                    'text': 'request pushback', 'kind': 'pushback'}],
}
window.refresh()
check('transcript rendered',
      'request pushback' in window.radio_log.toPlainText())

# ---------------------------------------------------------------- buttons
window.stand_combo.setCurrentText('A01')
window.type_combo.setCurrentText('B738')
window._spawn_aircraft()
window.acid_combo.setCurrentText('SKY01')
window._request_pushback()
window._approve_pushback()
window.vehicle_combo.setCurrentText('FUEL')
window._dispatch_vehicle()
window.radio_channel.setCurrentText('CTAF')
window.radio_input.setText('request start-up')
window._transmit()
window._join_queue()
window._release_first()
window.console_input.setText('SEQ')
window._send_command()
window.algorithm_combo.setCurrentText('RULES')
window._apply_algorithm()

commands = sent()
expected = ['SPAWN A01 B738', 'PUSHBACK SKY01', 'APPROVE SKY01',
            'VEHICLE FUEL A01', 'CTAF CTAF request start-up', 'JOINQ SKY01',
            'RELEASE SNX03', 'SEQ', 'ALGO RULES']
check('button commands correct', commands == expected, f'-> {commands}')

window.refresh_timer.stop()
bridge.close()
print('\nPORTAL CHECKS', 'PASSED' if ok else 'FAILED')
sys.exit(0 if ok else 1)
