"""Model Testing tab: run experiments and read the report from SQLite.

The dataset selector is filled from files that actually load, the run happens in
a QThread, and the report is rebuilt from stored rows only.
"""

from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox,
                             QFileDialog, QGroupBox, QHBoxLayout, QHeaderView,
                             QLabel, QPlainTextEdit, QProgressBar,
                             QPushButton, QSpinBox, QTableWidget,
                             QTableWidgetItem, QVBoxLayout, QWidget)

from ..engine import config as cfg
from ..engine.airport import default_geometry
from ..engine.metrics import TruthView
from ..engine.models import MODEL_ORDER, get_model
from ..engine.types import Snapshot
from ..export import write_report_csv, write_report_png
from ..sources.datasets import available_datasets
from ..sources.sim_source import SimSource
from ..sources.trajair import TrajAirReplay, truth_from_samples
from ..storage import DEFAULT_DB, Database
from ..workers import ModelTestWorker
from . import theme
from .replay import ReplayPanel


class ModelTestingTab(QWidget):
    """Configure a run, watch it happen, then read the saved report."""

    def __init__(self, db_path=None, settings: cfg.EngineSettings | None = None,
                 dataset_directories=None, parent=None) -> None:
        super().__init__(parent)
        self.db_path = str(db_path or DEFAULT_DB)
        self.settings = settings or cfg.EngineSettings()
        self.dataset_directories = dataset_directories
        self.worker: ModelTestWorker | None = None
        self.report_run_id: int | None = None
        self.choices: list = []
        self._queue: list[tuple[str, int]] = []
        self._saved: list[int] = []

        layout = QVBoxLayout(self)

        dataset_row = QHBoxLayout()
        dataset_row.addWidget(QLabel('Dataset'))
        self.dataset_combo = QComboBox()
        dataset_row.addWidget(self.dataset_combo, 1)
        self.refresh_button = QPushButton('Refresh')
        self.refresh_button.clicked.connect(self.refresh_datasets)
        dataset_row.addWidget(self.refresh_button)
        layout.addLayout(dataset_row)

        controls = QGroupBox('Experiment')
        controls_layout = QHBoxLayout(controls)
        controls_layout.addWidget(QLabel('Models'))
        self.model_checks: dict[str, QCheckBox] = {}
        for name in MODEL_ORDER:
            box = QCheckBox(get_model(name).label)
            box.setChecked(name == 'physics')
            if name == 'ml' and not get_model('ml').available():
                box.setEnabled(False)
                box.setToolTip('train a model first: python -m '
                               'skynexius.cli train-ml')
            self.model_checks[name] = box
            controls_layout.addWidget(box)
        controls_layout.addWidget(QLabel('Seeds'))
        self.seeds = QSpinBox()
        self.seeds.setRange(1, 5)
        self.seeds.setValue(1)
        controls_layout.addWidget(self.seeds)
        controls_layout.addWidget(QLabel('Sim minutes'))
        self.minutes = QSpinBox()
        self.minutes.setRange(1, 60)
        self.minutes.setValue(5)
        controls_layout.addWidget(self.minutes)
        controls_layout.addStretch(1)
        self.run_button = QPushButton('Run experiment')
        self.run_button.clicked.connect(self.start)
        self.cancel_button = QPushButton('Cancel')
        self.cancel_button.setEnabled(False)
        self.cancel_button.clicked.connect(self.cancel)
        controls_layout.addWidget(self.run_button)
        controls_layout.addWidget(self.cancel_button)
        layout.addWidget(controls)

        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        layout.addWidget(self.progress)
        self.status = QLabel('No data yet - run Model Testing')
        self.status.setStyleSheet(f'color: {theme.MUTED.name()};')
        layout.addWidget(self.status)

        body = QHBoxLayout()
        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(
            ['Run', 'Model', 'Seed', 'Status', 'Frames', 'Accuracy', 'Recall'])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection)
        self.table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.itemSelectionChanged.connect(self._on_row_selected)
        body.addWidget(self.table, 2)

        self.report = QPlainTextEdit()
        self.report.setReadOnly(True)
        body.addWidget(self.report, 3)
        layout.addLayout(body, 1)

        export_row = QHBoxLayout()
        self.csv_button = QPushButton('Export CSV')
        self.csv_button.setEnabled(False)
        self.csv_button.clicked.connect(self._export_csv_dialog)
        self.png_button = QPushButton('Export PNG')
        self.png_button.setEnabled(False)
        self.png_button.clicked.connect(self._export_png_dialog)
        self.export_label = QLabel('')
        self.export_label.setStyleSheet(f'color: {theme.MUTED.name()};')
        export_row.addWidget(self.csv_button)
        export_row.addWidget(self.png_button)
        export_row.addWidget(self.export_label, 1)
        layout.addLayout(export_row)

        replay_box = QGroupBox('Replay stored frames')
        replay_layout = QVBoxLayout(replay_box)
        self.replay = ReplayPanel(default_geometry(self.settings))
        replay_layout.addWidget(self.replay)
        replay_box.setMaximumHeight(330)
        layout.addWidget(replay_box)

        self.refresh_datasets()
        self.load_runs()

    # ------------------------------------------------------------------
    def refresh_datasets(self) -> None:
        self.choices = available_datasets(self.dataset_directories)
        self.dataset_combo.blockSignals(True)
        self.dataset_combo.clear()
        self.dataset_combo.addItems([choice.label for choice in self.choices])
        self.dataset_combo.blockSignals(False)
        self.status.setText(f'{len(self.choices)} dataset(s) available')

    def selected_models(self) -> list[str]:
        return [name for name, box in self.model_checks.items()
                if box.isChecked()]

    def build_queue(self) -> list[tuple[str, int]]:
        """One experiment per (model, seed) pair."""
        return [(model, seed) for model in self.selected_models()
                for seed in range(self.seeds.value())]

    def _selected_choice(self):
        index = self.dataset_combo.currentIndex()
        return self.choices[index] if 0 <= index < len(self.choices) else None

    # ------------------------------------------------------------------
    def start(self) -> None:
        if self.worker is not None and self.worker.isRunning():
            return
        self._queue = self.build_queue()
        if not self._queue:
            self.status.setText('Select at least one model')
            return
        self._saved = []
        self._cancelled = False
        self.run_button.setEnabled(False)
        self.cancel_button.setEnabled(True)
        self.progress.setValue(0)
        self._start_next()

    def _start_next(self) -> None:
        if not self._queue:
            self.run_button.setEnabled(True)
            self.cancel_button.setEnabled(False)
            self.status.setText(
                'cancelled' if getattr(self, '_cancelled', False)
                else 'finished - results are saved')
            self.load_runs()
            return
        model, seed = self._queue.pop(0)
        try:
            source, truth = self._build_source(seed)
        except Exception as error:
            self._queue.clear()
            self.run_button.setEnabled(True)
            self.cancel_button.setEnabled(False)
            self.status.setText(
                f'cannot start: {type(error).__name__}: {error}')
            return
        self.worker = ModelTestWorker(
            source, truth, self.db_path, settings=self.settings,
            seed=seed, model=model, step_s=1.0)
        self.worker.progress.connect(self._on_progress)
        self.worker.run_saved.connect(self._on_saved)
        self.worker.failed.connect(self._on_failed)
        self.worker.status.connect(
            lambda text, name=model, run_seed=seed: self.status.setText(
                f'{name} seed {run_seed}: {text}'))
        self.worker.finished.connect(self._on_thread_finished)
        self.status.setText(f'running {model} seed {seed}')
        self.worker.start()

    def _build_source(self, seed: int):
        choice = self._selected_choice()
        if choice is None or choice.kind == 'SIM':
            source = SimSource(seed=seed,
                               duration_s=self.minutes.value() * 60.0,
                               headway_s=60.0)
            return source, self._sim_truth(source)
        source = TrajAirReplay(Path(choice.path))
        return (source, truth_from_samples(source.samples, cfg.get_airport(),
                                           self.settings))

    @staticmethod
    def _sim_truth(source: SimSource):
        """Truth factory for the simulation: resolved after the run.

        The sim's landing times only exist once it has finished, so the worker
        is given a callable. It returns the landings of aircraft the station
        could actually observe (ADS-B or radio), so silent unequipped traffic is
        not graded.
        """
        def truth() -> TruthView:
            return TruthView(landings=source.truth_landings(),
                             source='simulation')
        return truth

    # ------------------------------------------------------------------
    def _on_progress(self, done_s: int, total_s: int) -> None:
        self.progress.setValue(min(100, int(100 * done_s / max(total_s, 1))))

    def _on_saved(self, run_id: int) -> None:
        self._saved.append(run_id)
        self.load_runs()
        self.show_report(run_id)
        self.status.setText(f'saved run #{run_id}')

    def _on_failed(self, message: str) -> None:
        self._queue.clear()
        self.status.setText(f'error: {message}')

    def _on_thread_finished(self) -> None:
        self._start_next()

    def cancel(self) -> None:
        self._queue.clear()
        self._cancelled = True
        if self.worker is not None and self.worker.isRunning():
            self.worker.request_stop()
            self.worker.wait(3000)

    def shutdown(self) -> None:
        self.cancel()

    # ------------------------------------------------------------------
    def load_runs(self) -> None:
        """Fill the table from stored rows only; '-' when a metric is absent."""
        with Database(self.db_path) as database:
            rows = database.runs(limit=50)
            metrics = {row['id']: database.metrics_for(row['id'])
                       for row in rows}
        self.table.setUpdatesEnabled(False)
        self.table.setRowCount(len(rows))
        for index, run in enumerate(rows):
            found = metrics.get(run['id'], {})
            values = [str(run['id']), run['model'], str(run['seed']),
                      run['status'], str(run['frames']),
                      self._fmt(found.get('landing_order_accuracy')),
                      self._fmt(found.get('breakdown_recall'))]
            for column, text in enumerate(values):
                item = QTableWidgetItem(text)
                if column == 0:
                    item.setData(Qt.ItemDataRole.UserRole, run['id'])
                self.table.setItem(index, column, item)
        self.table.setUpdatesEnabled(True)
        if not rows:
            self.report.setPlainText('No data yet - run Model Testing')

    @staticmethod
    def _fmt(value) -> str:
        return '-' if value is None else f'{value:.3f}'

    def _on_row_selected(self) -> None:
        row = self.table.currentRow()
        if row < 0:
            return
        item = self.table.item(row, 0)
        if item is not None:
            self.show_report(int(item.data(Qt.ItemDataRole.UserRole)))

    def show_report(self, run_id: int) -> None:
        """Report one saved run, from stored rows only."""
        with Database(self.db_path) as database:
            report = database.report(run_id)
        if report is None:
            self.report.setPlainText(f'no stored run #{run_id}')
            self.report_run_id = None
            self.csv_button.setEnabled(False)
            self.png_button.setEnabled(False)
            return
        self.report_run_id = run_id
        self.csv_button.setEnabled(True)
        self.png_button.setEnabled(True)
        run = report['run']
        lines = [f'run #{run["id"]}  {run["created_utc"]}',
                 f'source        {run["source_name"]} ({run["source_kind"]})',
                 f'seed          {run["seed"]}   model {run["model"]}',
                 f'engine        {run["engine_version"]}  '
                 f'commit {run["git_commit"] or "-"}',
                 f'status        {run["status"]}  frames {run["frames"]}  '
                 f'hours {run["hours"]}', '']
        if run['status'] != 'ok':
            lines.append('note          no observed landing order: accuracy '
                         'metrics unavailable')
        if not report['metrics']:
            lines.append('metrics       none stored (no observed landing order)')
        for row in report['metrics']:
            unit = f' {row["unit"]}' if row['unit'] else ''
            lines.append(f'  {row["metric"]:<32} {row["value"]:>10.3f}{unit}')
        lines += ['', f'landings      {len(report["landings"])}',
                  f'alerts        {len(report["alerts"])}',
                  f'aircraft      {len(report["aircraft"])}']
        self.report.setPlainText('\n'.join(lines))
        self._load_replay(run_id)

    def _load_replay(self, run_id: int) -> None:
        """Load exactly the stored frames of one run into the transport."""
        with Database(self.db_path) as database:
            payloads = database.frames(run_id)
        self.replay.set_frames([Snapshot.from_dict(payload)
                                for payload in payloads])

    # ------------------------------------------------------------------
    def _current_report(self) -> dict | None:
        if self.report_run_id is None:
            return None
        with Database(self.db_path) as database:
            return database.report(self.report_run_id)

    def export_csv(self, path):
        """Write the selected run's report; exports only stored values."""
        report = self._current_report()
        if report is None:
            self.status.setText('select a stored run first')
            return None
        written = write_report_csv(report, path)
        self.export_label.setText(f'CSV written to {written}')
        return written

    def export_png(self, path):
        """Write the selected run's chart PNG; exports only stored values."""
        report = self._current_report()
        if report is None:
            self.status.setText('select a stored run first')
            return None
        written = write_report_png(report, path)
        self.export_label.setText(f'PNG written to {written}')
        return written

    def _export_csv_dialog(self) -> None:
        if self.report_run_id is None:
            return
        default = Path('data') / 'exports' / f'run_{self.report_run_id}.csv'
        path, _ = QFileDialog.getSaveFileName(
            self, 'Export report CSV', str(default), 'CSV files (*.csv)')
        if path:
            self.export_csv(path)

    def _export_png_dialog(self) -> None:
        if self.report_run_id is None:
            return
        default = Path('data') / 'exports' / f'run_{self.report_run_id}.png'
        path, _ = QFileDialog.getSaveFileName(
            self, 'Export report PNG', str(default), 'PNG images (*.png)')
        if path:
            self.export_png(path)

