"""Headless UI test: portal widgets and buttons without a running simulation.

Run from the repository root with:  python scripts/tests/test_portal.py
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

from PyQt6.QtWidgets import QApplication, QTabWidget           # noqa: E402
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

# ---------------------------------------------------------------- tab set
tabs = window.findChild(QTabWidget)
names = [tabs.tabText(index) for index in range(tabs.count())]
check('seven tabs, no apron', names == ['Traffic', 'Weather', 'Radio',
                                        'Algorithm', 'Console', 'Data',
                                        'Modes'], f'-> {names}')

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

# --------------------------------------------------------------- data tab
check('trace browser lists the recorded traces', len(window.traces) >= 2,
      f"-> {[trace['name'] for trace in window.traces]}")
window.trace_table.selectRow(0)
check('trace preview rendered',
      'callsign' in window.trace_preview.toPlainText(),
      f"-> {window.trace_preview.toPlainText()[:40]!r}")
check('no apron widget remains', not hasattr(window, 'stand_table')
      and not hasattr(window, 'apron_data'))

window.adsb_data = {'mode': 'REPLAY', 'source': 'data/adsb/n57_trace.csv',
                    'created': 12, 'errors': 0, 'aircraft': 12}
window.refresh()
check('adsb status rendered',
      'REPLAY' in window.adsb_status.text()
      and '12' in window.adsb_status.text(),
      f"-> {window.adsb_status.text()[:40]}")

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
    # Modes-tab payload (published by the RULES algorithm)
    'mode': 'STAFF', 'advisor_enabled': False, 'unicom_enabled': False,
    'pattern': [{'acid': 'SKY01', 'leg': 'FINAL', 'type': 'SR22',
                 'distance_nm': 2.4, 'extends': 0, 'orbits': 0,
                 'go_arounds': 0},
                {'acid': 'SKY02', 'leg': 'DOWNWIND', 'type': 'C172',
                 'distance_nm': 4.1, 'extends': 1, 'orbits': 0,
                 'go_arounds': 0}],
    'advisories': [{'acid': 'SKY02', 'kind': 'ORDER', 'rank': 2,
                    'gap_s': 42.0, 'leader': 'SKY01',
                    'message': 'SKY02: predicted number 2 behind SKY01',
                    'reason': 'SR22 straight-in, 25 kt faster, '
                              'predicted gap 42 s',
                    'time': 12.0},
                   {'acid': 'SKY01', 'kind': 'CONFLICT', 'rank': 1,
                    'gap_s': 12.0, 'leader': 'SKY02',
                    'message': 'SKY01: predicted 12 s behind SKY02, '
                               'number 1 to land',
                    'reason': 'SR22 straight-in, 25 kt faster, '
                              'predicted gap 12 s',
                    'time': 12.0}],
    'beliefs': {'SKY02': [{'acid': 'SKY01', 'leg': 'FINAL',
                           'distance_nm': 2.4, 'source': 'RADIO',
                           'aircraft_type': 'SR22', 'speed_kt': 110.0,
                           'age': 3.0}]},
}
window.mute_check.setChecked(True)      # keep the test headless and silent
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

# --------------------------------------------------------------- modes tab
check('staff page shows the predicted order',
      window.staff_table.rowCount() == 2,
      f"-> {window.staff_table.rowCount()} rows")
check('staff page lists the radio-only ghost',
      window.ghost_table.rowCount() == 1
      and window.ghost_table.item(0, 0).text() == 'SKY01',
      f"-> {window.ghost_table.rowCount()} ghosts")
check('staff page carries the reason in the warning',
      'kt faster' in window.staff_warnings.toPlainText(),
      f"-> {window.staff_warnings.toPlainText()[:40]!r}")

window.pilot_combo.setCurrentText('SKY02')
window.refresh()
check('pilot page shows the advisory card',
      'SKY02' in window.advisory_card.text(),
      f"-> {window.advisory_card.text()[:40]!r}")
check('pilot page shows the reason',
      'reason' in window.advisory_reason.text(),
      f"-> {window.advisory_reason.text()[:40]!r}")
check('pilot page shows the belief table',
      window.belief_table.rowCount() == 1,
      f"-> {window.belief_table.rowCount()} contacts")

# ------------------------------------------------------------- radio tab
window.radio_data = {
    'frequencies': {'CTAF': '122.800', 'GND': '121.900',
                    'TWR': '118.500', 'ATIS': '133.400'},
    'atis_letter': 'B', 'count': 1,
    'transcript': [{'clock': '12:00:00', 'sender': 'SKY01', 'channel': 'GND',
                    'text': 'request pushback', 'kind': 'pushback'}],
    'unicom': {'enabled': True, 'requests': 1, 'replies': 1, 'refused': 0,
               'last': {'text': 'New Garden traffic, automated advisory. '
                                'Traffic: Bonanza straight-in, four miles.',
                        'words': 11, 'seconds': 4.0, 'ok': True,
                        'violations': []}},
}
window.refresh()
check('transcript rendered',
      'request pushback' in window.radio_log.toPlainText())
check('automated advisory status rendered',
      'automated advisory on' in window.unicom_label.text()
      and 'compliant' in window.unicom_label.text(),
      f"-> {window.unicom_label.text()[:60]}")
check('advisory page shows the broadcast',
      'Bonanza' in window.broadcast_label.text(),
      f"-> {window.broadcast_label.text()[:40]!r}")
check('advisory page shows the compliance badge',
      'compliant' in window.compliance_label.text(),
      f"-> {window.compliance_label.text()[:40]!r}")

# ---------------------------------------------------------------- buttons
window.acid_combo.setCurrentText('SKY01')
window.radio_channel.setCurrentText('CTAF')
window.radio_input.setText('request start-up')
window._transmit()
window._join_queue()
window._release_first()
window.console_input.setText('SEQ')
window._send_command()
window.algorithm_combo.setCurrentText('RULES')
window._apply_algorithm()

# Data tab: replay the highlighted trace, then return to the scenario
window.trace_table.selectRow(0)
window._use_trace()
window._start_live()
window._return_to_simulation()

# Modes tab: switching the mode drives the simulation
window.mode_combo.setCurrentIndex(1)        # PILOT
window._request_advisory()                  # mic clicks (2)

commands = sent()
expected = ['CTAF CTAF request start-up', 'JOINQ SKY01', 'RELEASE SNX03',
            'SEQ', 'ALGO RULES',
            f"ADSB REPLAY {window.traces[0]['path']}",
            'ADSB LIVE', 'ADSB OFF',
            'MODE PILOT', 'UNICOM REQUEST']
check('button commands correct', commands == expected, f'-> {commands}')
check('mode page switched to the pilot view',
      window.mode_pages.currentIndex() == 1
      and window.mode == 'PILOT',
      f'-> index {window.mode_pages.currentIndex()}, mode {window.mode}')

# The word "advisory" in the radio console is the demonstration trigger
window.radio_input.setText('advisory')
window._transmit()
check('typing advisory requests the automated broadcast',
      sent() == ['UNICOM REQUEST'])

# Mute toggle reaches the speaker
window.mute_check.setChecked(False)
check('mute toggle releases the speaker', not window.speaker.muted)
window.mute_check.setChecked(True)
check('mute toggle silences the speaker', window.speaker.muted)

window.refresh_timer.stop()
bridge.close()
print('\nPORTAL CHECKS', 'PASSED' if ok else 'FAILED')
sys.exit(0 if ok else 1)
