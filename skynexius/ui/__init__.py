"""PyQt6 presentation layer.

Widgets read :class:`~skynexius.engine.types.Snapshot` objects and nothing
else. They never touch a source, never compute an ETA and never look at
simulation truth.
"""

__all__ = ['main_window', 'map_widget', 'order_strip', 'alerts', 'home_tab',
           'pilot_view', 'advisory_page', 'settings_tab', 'stats_tab',
           'testing_tab', 'replay', 'theme']
