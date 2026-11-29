"""Phase 5 checks: Pilot View, Automated Advisory page, Settings persistence.

Run:  python tests/test_phase5.py

Everything renders offscreen; no window is opened and no sound is played.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PyQt6.QtWidgets import QApplication                      # noqa: E402

from harness import Checker                                   # noqa: E402
from skynexius import settings_store                          # noqa: E402
from skynexius.engine import config as cfg                     # noqa: E402
from skynexius.engine.airport import PatternGeometry           # noqa: E402
from skynexius.engine.types import (Advisory, OrderEntry,      # noqa: E402
                                    Snapshot, Track)
from skynexius.ui.advisory_page import (AdvisoryPage,          # noqa: E402
                                        REPLY_MAX_AGE_S)
from skynexius.ui.main_window import MainWindow                # noqa: E402
from skynexius.ui.pilot_view import PilotView                   # noqa: E402
from skynexius.ui.settings_tab import SettingsTab              # noqa: E402

APP = QApplication.instance() or QApplication([])

GEOMETRY = PatternGeometry(cfg.get_airport(), cfg.EngineSettings())
LAT, LON = GEOMETRY.to_latlon(GEOMETRY.abeam)


def track(callsign: str, alt_agl: float, gs_kt: float, leg: str,
          eta_s: float, sigma_s: float) -> Track:
    return Track(track_id=callsign, callsign=callsign, is_ghost=False,
                 lat_deg=LAT, lon_deg=LON,
                 alt_ft=GEOMETRY.elevation_ft + alt_agl, gs_kt=gs_kt,
                 trk_deg=200.0, vs_fpm=0.0, sigma_nm=0.05,
                 first_seen_s=0.0, last_seen_s=100.0, leg=leg,
                 leg_confidence=0.9, eta_s=eta_s, eta_sigma_s=sigma_s)


def snapshot(t_s: float = 100.0, advisory_age_s: float = 5.0) -> Snapshot:
    return Snapshot(
        t_s=t_s,
        tracks=(track('N123AB', 900.0, 95.0, 'DOWNWIND', 140.0, 12.0),
                track('N456CD', 700.0, 80.0, 'BASE', 120.0, 9.0)),
        order=(OrderEntry(1, 'N456CD', 'N456CD', 120.0, 9.0, 0.7),
               OrderEntry(2, 'N123AB', 'N123AB', 140.0, 12.0, 0.6)),
        advisories=(Advisory('a1', 'order_behind', 'N123AB',
                             'N123AB predicted number 2 behind N456CD',
                             'info', t_s - advisory_age_s),),
    )


def main() -> int:
    checker = Checker('Phase 5: Pilot View, Advisory page, Settings')

    # ------------------------------------------------------ settings store
    defaults = settings_store.settings_dict()
    checker.check('settings_dict returns every field',
                  len(defaults) == len(settings_store.FIELD_NAMES),
                  f'-> {len(defaults)} fields')
    checker.check('default overrides are empty',
                  settings_store.overrides_of(cfg.EngineSettings()) == {})

    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / 'settings.json'
        changed = cfg.EngineSettings(min_gap_s=75.0, mc_draws=500)
        saved = settings_store.save_settings(changed, path)
        payload = json.loads(path.read_text(encoding='utf-8'))
        checker.check('save_settings writes only overrides',
                      payload == {'min_gap_s': 75.0, 'mc_draws': 500},
                      f'-> {payload}')
        checker.check('save_settings returns the path', saved == path)
        loaded = settings_store.load_settings(path)
        checker.check('load_settings restores overrides',
                      loaded.min_gap_s == 75.0 and loaded.mc_draws == 500)
        checker.check('load_settings keeps defaults elsewhere',
                      loaded.warn_margin_s == defaults['warn_margin_s'])

        path.write_text(json.dumps({'not_a_setting': 1}), encoding='utf-8')
        try:
            settings_store.load_settings(path)
            unknown_rejected = False
        except ValueError:
            unknown_rejected = True
        checker.check('unknown setting key is rejected by load_settings',
                      unknown_rejected)

        settings_store.clear_settings(path)
        checker.check('clear_settings removes the file', not path.exists())

    # ---------------------------------------------------------- Pilot View
    view = PilotView(GEOMETRY)
    checker.check('pilot view starts empty',
                  view.status.text().startswith('No traffic'))
    view.apply_snapshot(snapshot())
    checker.check('pilot selector lists airborne callsigns',
                  [view.selector.itemText(i)
                   for i in range(view.selector.count())]
                  == ['N123AB', 'N456CD'])
    checker.check('pilot view defaults to the first aircraft',
                  view._own_callsign == 'N123AB')
    checker.check('pilot view shows the own leg',
                  view.fields['leg'].text() == 'DOWNWIND')
    checker.check('pilot view shows the predicted rank',
                  view.fields['rank'].text() == '2')
    checker.check('pilot view shows aircraft ahead',
                  view.fields['ahead'].text() == '1')
    checker.check('pilot view computes distance to threshold',
                  view.fields['distance_nm'].text() != '-',
                  f"-> {view.fields['distance_nm'].text()} nm")
    checker.check('pilot view computes height AGL',
                  view.fields['agl_ft'].text() == '900',
                  f"-> {view.fields['agl_ft'].text()} ft")
    checker.check('pilot view renders the whole order',
                  view.table.rowCount() == 2)
    relative = [view.table.item(row, 5).text() for row in range(2)]
    checker.check('pilot view marks the own aircraft and the one ahead',
                  relative == ['ahead', 'you'], f'-> {relative}')
    legs = [view.table.item(row, 2).text() for row in range(2)]
    checker.check('pilot view shows each ordered aircraft\'s leg',
                  legs == ['BASE', 'DOWNWIND'], f'-> {legs}')

    view.selector.setCurrentIndex(1)
    checker.check('pilot view follows the selector',
                  view.fields['leg'].text() == 'BASE')
    checker.check('pilot view rank updates for the new aircraft',
                  view.fields['rank'].text() == '1')
    view.set_stale(True, 12.5)
    checker.check('pilot view shows a stale badge',
                  view.stale_label.isVisibleTo(view))

    empty = PilotView(GEOMETRY)
    empty.apply_snapshot(Snapshot(t_s=1.0))
    checker.check('pilot view empty state has no order rows',
                  empty.table.rowCount() == 0)

    # ------------------------------------------------------ Advisory page
    page = AdvisoryPage()
    checker.check('advisory page starts empty',
                  page.reply.text().startswith('No advisory'))
    page.apply_snapshot(snapshot())
    checker.check('advisory page lists this update\'s advisories',
                  page.table.rowCount() == 1)
    checker.check('advisory page shows the advisory text',
                  page.reply.text() == 'N123AB predicted number 2 behind N456CD')
    checker.check('advisory page reports a fresh reply',
                  'within 60 s' in page.reply_age.text(),
                  f'-> {page.reply_age.text()}')
    page.apply_snapshot(snapshot(advisory_age_s=REPLY_MAX_AGE_S + 30.0))
    checker.check('advisory page flags a reply older than 60 s',
                  'STALE' in page.reply_age.text(),
                  f'-> {page.reply_age.text()}')
    page.set_stale(True, 8.0)
    checker.check('advisory page shows a stale badge',
                  page.stale_label.isVisibleTo(page))
    page.apply_snapshot(Snapshot(t_s=1.0))
    checker.check('advisory page empty state has no rows',
                  page.table.rowCount() == 0)

    # ------------------------------------------------------- Settings tab
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / 'settings.json'
        tab = SettingsTab(path=str(path))
        checker.check('settings tab edits every non-dict field',
                      len(tab._editors) == len(settings_store.FIELD_NAMES) - 1,
                      f'-> {len(tab._editors)} editors')
        checker.check('settings tab starts with no saved file',
                      not path.exists())
        tab._editors['min_gap_s'].setText('75.0')
        tab.save()
        written = json.loads(path.read_text(encoding='utf-8'))
        checker.check('settings tab saves only the changed value',
                      written == {'min_gap_s': 75.0}, f'-> {written}')
        checker.check('settings tab reports the save',
                      'Saved 1 change' in tab.status.text(),
                      f'-> {tab.status.text()}')

        reloaded = SettingsTab(path=str(path))
        checker.check('settings tab reloads the saved value',
                      reloaded._editors['min_gap_s'].text() == '75.0')

        reloaded._editors['min_gap_s'].setText('not a number')
        reloaded.save()
        checker.check('settings tab refuses a non-numeric value',
                      'Not saved' in reloaded.status.text(),
                      f'-> {reloaded.status.text()}')

        reloaded.reset()
        checker.check('settings tab reset removes the file',
                      not path.exists())
        checker.check('settings tab reset restores the default',
                      reloaded._editors['min_gap_s'].text()
                      == str(defaults['min_gap_s']))

    # ------------------------------------------------------------ window
    window = MainWindow()
    titles = [window.tabs.tabText(i)
              for i in range(window.tabs.count())]
    checker.check('main window has Home, Statistics, Model Testing, Settings',
                  titles == ['Home', 'Historical Statistics',
                             'Model Testing', 'Settings'], f'-> {titles}')
    checker.check('settings tab is a real SettingsTab',
                  isinstance(window.settings_tab, SettingsTab))
    checker.check('home tab hosts the Pilot View',
                  isinstance(window.home.pilot_view, PilotView))
    checker.check('home tab hosts the Advisory page',
                  isinstance(window.home.advisory_page, AdvisoryPage))
    window.home.apply_snapshot(snapshot())
    checker.check('home tab feeds the Pilot View',
                  window.home.pilot_view.table.rowCount() == 2)
    checker.check('home tab feeds the Advisory page',
                  window.home.advisory_page.table.rowCount() == 1)
    window.close()

    return checker.finish()


if __name__ == '__main__':
    sys.exit(main())
