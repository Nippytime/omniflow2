"""Native Windows authoring and execution entry point; shared workflow engine."""
from __future__ import annotations

import json
import os
import sys
import threading
import time
from pathlib import Path

import cv2

from PySide6.QtCore import QThread, QTimer, Qt, Signal
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog,
    QDialogButtonBox, QFormLayout, QHBoxLayout, QInputDialog, QLabel,
    QLineEdit, QListWidget, QMessageBox, QPushButton, QSpinBox, QVBoxLayout,
    QFrame, QSplitter, QTabWidget, QWidget, QTableWidget, QTableWidgetItem,
    QPlainTextEdit)

from swordx.detection import Viewport
from swordx.stats import SessionStats, format_duration
from swordx.workflows import BUILTIN, create_workflow, list_workflows, record_step
from .chains import ChainedRunner, read_chains, validate_plan
from .chains_ui import ChainLibraryDialog
from .engine import OmniRunner, validate_action, validate_condition
from .studio import RuleEditor, ZoneCaptureDialog
from .visual import condition_summary
from .windows_target import WindowsDevice, WindowsTarget, list_windows


def desktop_root() -> Path:
    root = Path(os.environ.get('LOCALAPPDATA', str(Path.home()))) / 'OmniFlow2'
    root.mkdir(parents=True, exist_ok=True)
    return root


def desktop_workflows(root: Path) -> dict:
    result = {}
    for name, folder in list_workflows(root).items():
        if name == BUILTIN:
            continue
        try:
            manifest = json.loads((folder / 'manifest.json').read_text(encoding='utf-8'))
            if Viewport.from_manifest(manifest).kind == 'windows':
                result[name] = folder
        except (OSError, ValueError, TypeError):
            continue
    return result


def button(text, callback):
    item = QPushButton(text)
    item.clicked.connect(callback)
    return item


from .native_actions import NativeActionDialog


class NativeStateDialog(QDialog):
    """Create a screenshot state without duplicating the recognition engine."""
    def __init__(self, folder, frame, viewport, parent=None):
        super().__init__(parent)
        self.folder, self.frame, self.viewport = folder, frame, viewport
        self.box = self.search = None
        self.conditions, self.actions = [], []
        self.setWindowTitle('Record Windows state')
        self.resize(620, 520)
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.name = QLineEdit()
        form.addRow('State name', self.name)
        self.image = button('Draw reference image', self._image)
        form.addRow('Reference image (optional with rules)', self.image)
        self.moving = QCheckBox('Find image anywhere in the search region')
        form.addRow(self.moving)
        form.addRow('Search area', button('Choose area (default: entire window)', self._search))
        self.passive = QCheckBox('WAIT / completed screen — no input')
        form.addRow(self.passive)
        self.end = QCheckBox('Count completed run when leaving this state')
        form.addRow(self.end)
        layout.addLayout(form)
        for label, name, add in [('Conditions (all must match)', 'conditions', self._rule),
                                 ('Actions (in order)', 'actions', self._action)]:
            layout.addWidget(QLabel(label))
            widget = QListWidget()
            setattr(self, name+'_list', widget)
            layout.addWidget(widget)
            row = QHBoxLayout()
            row.addWidget(button('Add', add))
            row.addWidget(button('Remove selected', lambda checked=False, n=name: self._remove(n)))
            layout.addLayout(row)
        controls = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        controls.accepted.connect(self.accept)
        controls.rejected.connect(self.reject)
        layout.addWidget(controls)

    def _pick(self, initial=None):
        dialog = ZoneCaptureDialog(self.frame, 'region', initial=initial,
                                   parent=self, viewport=self.viewport)
        return dialog.result_selection() if dialog.exec() == QDialog.Accepted else None

    def _image(self):
        region = self._pick(self.box)
        if region is not None:
            self.box = region
            self.image.setText('Reference selected — change')

    def _search(self):
        region = self._pick(self.search)
        if region is not None:
            self.search = region
            self.moving.setChecked(True)

    def _rule(self):
        dialog = RuleEditor(frame=self.frame, parent=self, viewport=self.viewport)
        if dialog.exec() == QDialog.Accepted:
            rule = dialog.result_rule()
            self.conditions.append(rule)
            self.conditions_list.addItem(condition_summary(rule))

    def _action(self):
        dialog = NativeActionDialog(self.frame, self.viewport, self)
        if dialog.exec() == QDialog.Accepted:
            action = dialog.result_action()
            self.actions.append(action)
            self.actions_list.addItem(action['kind'] + (' · repeat' if 'repeat' in action else ''))

    def _remove(self, name):
        widget = getattr(self, name+'_list')
        row = widget.currentRow()
        if row >= 0:
            getattr(self, name).pop(row)
            widget.takeItem(row)

    def accept(self):
        try:
            if self.box is None and not self.conditions:
                raise ValueError('Select an image or add a recognition condition')
            if self.passive.isChecked() and self.actions:
                raise ValueError('Remove actions from a WAIT state')
            if not self.passive.isChecked() and not self.actions:
                raise ValueError('Add an action or mark this as WAIT')
            for rule in self.conditions:
                validate_condition(rule, self.viewport.size)
            for action in self.actions:
                validate_action(action, self.viewport)
            search = None
            if self.moving.isChecked():
                if self.box is None:
                    raise ValueError('Moving recognition needs a reference image')
                search = self.search or [0, 0, *self.viewport.size]
            record_step(self.folder, self.name.text(), self.frame,
                        [tuple(self.box)] if self.box else [],
                        action_chain=self.actions, conditions=self.conditions,
                        condition_only=self.box is None, search_rect=search,
                        passive=self.passive.isChecked(), end=self.end.isChecked())
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, 'Cannot save state', str(exc))
            return
        super().accept()


class NativeWorker(QThread):
    decision = Signal(str)

    def __init__(self, info, source, workflows, *, live, parent=None):
        super().__init__(parent)
        self.info, self.source, self.workflows = info, source, workflows
        self.live = live
        self.cancel = threading.Event()
        self.paused = threading.Event()
        self.stats = SessionStats()
        self._frame_lock = threading.Lock()
        self._latest = None

    def _image(self, match, frame):
        with self._frame_lock:
            self._latest = (match, frame)

    def latest(self):
        with self._frame_lock:
            return self._latest

    def run(self):
        try:
            import win32api
            def allowed():
                # Hold F12 to stop. No global key hook or key interception.
                if win32api.GetAsyncKeyState(0x7B) & 0x8000:
                    self.cancel.set()
                return not self.cancel.is_set()
            device = WindowsDevice(WindowsTarget(self.info))
            options = dict(dry_run=not self.live, auto_relaunch=False, can_act=allowed,
                           is_paused=self.paused.is_set, image=self._image,
                           completed=lambda _: self.stats.complete())
            if isinstance(self.source, Path):
                runner = OmniRunner(device, self.source, '', **options)
            else:
                runner = ChainedRunner(device, self.source, self.workflows, '', **options)
            if self.live:
                self.decision.emit('Starting in 3 seconds — focus the target window. Hold F12 to stop.')
                for _ in range(30):
                    if not allowed() or self.cancel.wait(.1):
                        self.decision.emit('Stopped before input')
                        return
            previous = None
            was_paused = False
            while allowed():
                now = time.monotonic()
                if self.paused.is_set():
                    if not was_paused:
                        self.stats.pause(now)
                        if isinstance(runner, ChainedRunner):
                            runner.pause_started(now)
                        self.decision.emit('Paused — no input')
                        was_paused = True
                    self.cancel.wait(.05)
                    continue
                if was_paused:
                    self.stats.resume(now)
                    runner.resume_after_pause(now)
                    previous = None
                    was_paused = False
                from .engine import InputPaused
                try:
                    runner.step(now)
                except InputPaused:
                    continue
                if runner.last_decision != previous:
                    previous = runner.last_decision
                    self.decision.emit(previous)
                if getattr(runner, 'done', False):
                    break
                self.cancel.wait(.02)
            self.decision.emit('Stopped' if self.cancel.is_set() else 'Workflow chain completed')
        except Exception as exc:
            self.decision.emit(f'Stopped: {exc}')
        finally:
            self.stats.finish()
            self.cancel.set()


class DesktopWindow(QDialog):
    def __init__(self):
        super().__init__()
        self.root = desktop_root()
        self.worker = None
        self.last_stats = None
        self._displayed_frame = None
        self.setWindowTitle('OmniFlow 2 · Windows Automation')
        self.resize(1390, 870)
        self.setMinimumSize(1040, 700)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 14, 18, 14)
        layout.setSpacing(12)
        banner = QHBoxLayout()
        layout.addLayout(banner)
        title = QLabel('OMNIFLOW 2')
        title.setObjectName('brand')
        banner.addWidget(title)
        tagline = QLabel('LOCAL-FIRST · STATE-DRIVEN AUTOMATION')
        tagline.setObjectName('muted')
        banner.addWidget(tagline)
        banner.addStretch()
        self.summary = QLabel('0 / 1 SESSIONS')
        self.summary.setObjectName('summary')
        banner.addWidget(self.summary)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)
        dashboard = QWidget()
        self.tabs.addTab(dashboard, 'Dashboard')
        column = QVBoxLayout(dashboard)
        controls = QFrame()
        controls.setObjectName('panel')
        row = QHBoxLayout(controls)
        column.addWidget(controls)
        row.addWidget(QLabel('Application'))
        self.windows = QComboBox()
        self.windows.setMinimumWidth(200)
        row.addWidget(self.windows, 3)
        refresh = button('Refresh', self.refresh_windows)
        row.addWidget(refresh)
        row.addWidget(QLabel('Workflow'))
        self.workflows = QComboBox()
        row.addWidget(self.workflows, 2)
        start = button('Start', lambda: self.start(False))
        start.setObjectName('success')
        row.addWidget(start)
        self.pause_button = button('Pause / Resume', self.pause)
        self.pause_button.setObjectName('gold')
        self.pause_button.setEnabled(False)
        row.addWidget(self.pause_button)
        self.stop_button = button('Stop', self.stop)
        self.stop_button.setObjectName('danger')
        self.stop_button.setEnabled(False)
        row.addWidget(self.stop_button)
        chainbar = QHBoxLayout()
        column.addLayout(chainbar)
        chainbar.addWidget(QLabel('Workflow chain'))
        self.chains = QComboBox()
        self.chains.setMinimumWidth(185)
        chainbar.addWidget(self.chains, 2)
        edit_chains = button('Edit priorities / modes', self.edit_chains)
        chainbar.addWidget(edit_chains)
        start_chain = button('Start chain', lambda: self.start(True))
        start_chain.setObjectName('success')
        chainbar.addWidget(start_chain)
        studio = button('Open Studio', self.record_state)
        studio.setObjectName('gold')
        chainbar.addWidget(studio)
        chainbar.addStretch()
        self.live = QCheckBox('Allow real mouse and keyboard input (unchecked = dry run)')
        column.addWidget(self.live)
        split = QSplitter(Qt.Horizontal)
        column.addWidget(split, 1)
        left = QFrame()
        left.setObjectName('panel')
        left_col = QVBoxLayout(left)
        split.addWidget(left)
        left_col.addWidget(QLabel('ACTIVE APPLICATION · FOREGROUND INPUT'))
        self.session_table = QTableWidget(0, 5)
        self.session_table.setHorizontalHeaderLabels(['Application', 'Workflow', 'Status', 'Runs', 'Elapsed'])
        self.session_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.session_table.setSelectionBehavior(QTableWidget.SelectRows)
        left_col.addWidget(self.session_table)
        self.session_info = QLabel('Select an application and workflow to start.')
        self.session_info.setWordWrap(True)
        self.session_info.setObjectName('muted')
        left_col.addWidget(self.session_info)
        right = QFrame()
        right.setObjectName('panel')
        right_col = QVBoxLayout(right)
        split.addWidget(right)
        previewbar = QHBoxLayout()
        right_col.addLayout(previewbar)
        previewbar.addWidget(QLabel('SELECTED APPLICATION / PREVIEW'))
        self.preview_enabled = QCheckBox('Live')
        self.preview_enabled.setChecked(True)
        previewbar.addWidget(self.preview_enabled)
        preview = button('Capture preview', self.capture_preview)
        previewbar.addWidget(preview)
        self.preview = QLabel('Select an application or start a session')
        self.preview.setObjectName('preview')
        self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setMinimumSize(360, 230)
        self.preview.setMaximumHeight(420)
        right_col.addWidget(self.preview, 1)
        right_col.addWidget(QLabel('ACTIVITY LOG / DECISION HISTORY'))
        self.logs = QPlainTextEdit()
        self.logs.setReadOnly(True)
        self.logs.setMaximumBlockCount(250)
        right_col.addWidget(self.logs, 1)
        split.setSizes([730, 600])

        library = QWidget()
        self.tabs.addTab(library, 'Workflow Library & Studio')
        lib_col = QVBoxLayout(library)
        bar = QHBoxLayout()
        lib_col.addLayout(bar)
        bar.addWidget(QLabel('VISUAL WORKFLOWS'))
        bar.addStretch()
        new = button('+ New', self.new_workflow)
        duplicate = button('Duplicate', self.duplicate_workflow)
        open_studio = button('Open Studio', self.open_library_studio)
        open_studio.setObjectName('gold')
        reload = button('Refresh', self.refresh_workflows)
        for item in (new, duplicate, open_studio, reload):
            bar.addWidget(item)
        self.workflow_table = QTableWidget(0, 3)
        self.workflow_table.setHorizontalHeaderLabels(['Workflow', 'States', 'Stored folder'])
        self.workflow_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.workflow_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.workflow_table.cellDoubleClicked.connect(lambda *_: self.open_library_studio())
        lib_col.addWidget(self.workflow_table, 1)
        tip = QLabel('Record and edit states, regions, WHEN conditions and THEN actions in the original Workflow Studio. '
                     'Use Dashboard to chain workflows and choose priorities.')
        tip.setWordWrap(True)
        tip.setObjectName('muted')
        lib_col.addWidget(tip)
        self.status = QLabel('Ready. Hold F12 to stop a running session.')
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.edit_controls = [refresh, edit_chains, studio, new, duplicate, open_studio, reload, preview, self.workflow_table]
        self.run_buttons = [start, start_chain]
        self.refresh_windows()
        self.refresh_workflows()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(100)

    def _decision(self, message):
        self.status.setText(message)
        self.logs.appendPlainText(message)

    def _draw_frame(self, frame):
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        image = QImage(rgb.data, rgb.shape[1], rgb.shape[0], rgb.strides[0], QImage.Format_RGB888)
        self.preview.setPixmap(QPixmap.fromImage(image).scaled(
            self.preview.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def capture_preview(self):
        try:
            frame, _ = self.capture()
            self._draw_frame(frame)
        except Exception as exc:
            self._decision(f'Capture unavailable: {exc}')

    def _tick(self):
        worker = self.worker
        if worker is None:
            return
        stats = worker.stats.snapshot()
        self.session_table.setRowCount(1)
        values = (worker.info.title, self._session_name,
                  'Paused' if worker.paused.is_set() else ('Running' if worker.live else 'Dry run'),
                  str(stats.runs), format_duration(stats.elapsed))
        for index, value in enumerate(values):
            item = self.session_table.item(0, index)
            if item is None:
                self.session_table.setItem(0, index, QTableWidgetItem(value))
            elif item.text() != value:
                item.setText(value)
        latest = worker.latest()
        if latest is not None:
            match, frame = latest
            if self.preview_enabled.isChecked() and latest is not self._displayed_frame:
                self._draw_frame(frame)
                self._displayed_frame = latest
            self.session_info.setText(f'{match.label} · {match.confidence:.0%} confidence\n'
                                      f'{stats.runs} runs · Avg {format_duration(stats.average)} · '
                                      f'Total {format_duration(stats.elapsed)}')

    def pause(self):
        if self.worker is None:
            return
        if self.worker.paused.is_set():
            self.worker.paused.clear()
        else:
            self.worker.paused.set()

    def open_library_studio(self):
        row = self.workflow_table.currentRow()
        if row >= 0 and self.workflow_table.item(row, 0):
            self.workflows.setCurrentText(self.workflow_table.item(row, 0).text())
        self.record_state()

    def duplicate_workflow(self):
        from swordx.storage import duplicate_workflow
        row = self.workflow_table.currentRow()
        if row >= 0 and self.workflow_table.item(row, 0):
            self.workflows.setCurrentText(self.workflow_table.item(row, 0).text())
        name = self.workflows.currentText()
        if not name:
            return
        copy, ok = QInputDialog.getText(self, 'Duplicate workflow', 'New workflow name:',
                                        text=name[:41] + ' (copy)')
        if ok:
            try:
                duplicate_workflow(name, copy, base=self.root)
                self.refresh_workflows()
                self.workflows.setCurrentText(copy.strip())
            except (ValueError, OSError) as exc:
                QMessageBox.warning(self, 'Cannot duplicate workflow', str(exc))

    def refresh_windows(self):
        selected = self.windows.currentData()
        self.windows.clear()
        try:
            for info in list_windows():
                self.windows.addItem(f'{info.title} · PID {info.pid}', info)
                if selected is not None and info.identity == selected.identity:
                    self.windows.setCurrentIndex(self.windows.count() - 1)
        except Exception as exc:
            self.status.setText(str(exc))

    def refresh_workflows(self):
        self.library = desktop_workflows(self.root)
        selected = self.workflows.currentText()
        self.workflows.clear()
        for name, folder in self.library.items():
            self.workflows.addItem(name, folder)
        if selected in self.library:
            self.workflows.setCurrentText(selected)
        self.workflow_table.setRowCount(len(self.library))
        for row, (name, folder) in enumerate(self.library.items()):
            try:
                count = len(json.loads((folder / 'manifest.json').read_text(encoding='utf-8'))['states'])
            except (OSError, ValueError, KeyError):
                count = 0
            for col, value in enumerate((name, str(count), str(folder))):
                self.workflow_table.setItem(row, col, QTableWidgetItem(value))
        self.workflow_table.resizeColumnsToContents()
        chain_name = self.chains.currentText()
        self.chains.clear()
        try:
            self.chains.addItems(list(read_chains(self.root)))
            if self.chains.findText(chain_name) >= 0:
                self.chains.setCurrentText(chain_name)
        except (ValueError, OSError) as exc:
            self.status.setText(str(exc))

    def capture(self):
        info = self.windows.currentData()
        if info is None:
            raise ValueError('Select a target window first')
        frame = WindowsTarget(info).capture().pixels
        return frame, Viewport('windows', (frame.shape[1], frame.shape[0]))

    def new_workflow(self):
        try:
            _, viewport = self.capture()
            name, accepted = QInputDialog.getText(self, 'New workflow', 'Workflow name')
            if accepted:
                create_workflow(name, self.root, viewport=viewport)
                self.refresh_workflows()
                self.workflows.setCurrentText(name.strip())
        except Exception as exc:
            QMessageBox.warning(self, 'Cannot create workflow', str(exc))

    def record_state(self):
        try:
            from .studio import OmniStudio
            info = self.windows.currentData()
            if info is None:
                raise ValueError('Select a target application first')
            target = WindowsTarget(info)
            dialog = OmniStudio('', self.workflows.currentText(), self, base=self.root,
                                native_capture=lambda: target.capture().pixels)
            dialog.exec()
            selected = dialog.selected_workflow
            self.refresh_workflows()
            if selected in self.library:
                self.workflows.setCurrentText(selected)
        except Exception as exc:
            QMessageBox.warning(self, 'Cannot open Studio', str(exc))

    def edit_chains(self):
        try:
            ChainLibraryDialog(self.root, self.library, self).exec()
            self.refresh_workflows()
        except Exception as exc:
            QMessageBox.warning(self, 'Cannot edit chains', str(exc))

    def start(self, chain):
        if self.worker is not None:
            return
        try:
            info = self.windows.currentData()
            if info is None:
                raise ValueError('Select a target window')
            if chain:
                if not self.live.isChecked():
                    raise ValueError('Use a single workflow for dry-run inspection; chain dry-run completion is not supported yet')
                source = validate_plan(read_chains(self.root)[self.chains.currentText()], self.library)
            else:
                source = self.workflows.currentData()
                if source is None:
                    raise ValueError('Select a workflow')
            self.worker = NativeWorker(info, source, self.library,
                                       live=self.live.isChecked(), parent=self)
            self._session_name = source.name if chain else self.workflows.currentText()
            self._displayed_frame = None
            self.worker.decision.connect(self._decision)
            self.worker.finished.connect(self._finished)
            for control in [self.windows, self.workflows, self.chains, self.live,
                            *self.edit_controls, *self.run_buttons]:
                control.setEnabled(False)
            self.summary.setText('1 / 1 SESSIONS')
            self.pause_button.setEnabled(True)
            self.stop_button.setEnabled(True)
            self.worker.start()
        except Exception as exc:
            QMessageBox.warning(self, 'Cannot start', str(exc))

    def stop(self):
        if self.worker is not None:
            self.worker.cancel.set()
            self.status.setText('Stop requested — no additional input authorized')

    def _finished(self):
        worker = self.worker
        self.worker = None
        if worker is not None:
            worker.deleteLater()
        for control in [self.windows, self.workflows, self.chains, self.live,
                        *self.edit_controls, *self.run_buttons]:
            control.setEnabled(True)
        self.stop_button.setEnabled(False)
        self.pause_button.setEnabled(False)
        self.summary.setText('0 / 1 SESSIONS')
        self.session_table.setRowCount(0)
        if worker is not None:
            stats = worker.stats.snapshot()
            self.session_info.setText(f'Last session · {stats.runs} runs · Avg {format_duration(stats.average)} · Total {format_duration(stats.elapsed)}')

    def reject(self):
        # Escape must not destroy a still-running worker.
        if self.worker is not None:
            self.stop()
        else:
            super().reject()

    def closeEvent(self, event):
        if self.worker is not None:
            self.stop()
            event.ignore()
        else:
            event.accept()


def main():
    if os.name != 'nt':
        raise SystemExit('The native Windows dashboard requires Windows')
    from .ui import STYLE
    app = QApplication(sys.argv)
    app.setStyleSheet(STYLE)
    window = DesktopWindow()
    window.show()
    return app.exec()


if __name__ == '__main__':
    raise SystemExit(main())
