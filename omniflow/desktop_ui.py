"""Native Windows authoring and execution entry point; shared workflow engine."""
from __future__ import annotations

import json
import os
import sys
import threading
from pathlib import Path

from PySide6.QtCore import QThread, Qt, Signal
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog,
    QDialogButtonBox, QFormLayout, QHBoxLayout, QInputDialog, QLabel,
    QLineEdit, QListWidget, QMessageBox, QPushButton, QSpinBox, QVBoxLayout)

from swordx.detection import Viewport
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

    def run(self):
        try:
            import win32api
            def allowed():
                # Hold F12 to stop. No global key hook or key interception.
                if win32api.GetAsyncKeyState(0x7B) & 0x8000:
                    self.cancel.set()
                return not self.cancel.is_set()
            device = WindowsDevice(WindowsTarget(self.info))
            options = dict(dry_run=not self.live, auto_relaunch=False, can_act=allowed)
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
            while allowed():
                runner.step()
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
            self.cancel.set()


class DesktopWindow(QDialog):
    def __init__(self):
        super().__init__()
        self.root = desktop_root()
        self.worker = None
        self.setWindowTitle('OmniFlow 2 — Windows automation')
        self.resize(760, 410)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel('Select a Windows application. Record what to recognize and what to do.'))
        self.windows = QComboBox()
        self.workflows = QComboBox()
        self.chains = QComboBox()
        form = QFormLayout()
        form.addRow('Target window', self.windows)
        form.addRow('Workflow', self.workflows)
        form.addRow('Saved chain', self.chains)
        layout.addLayout(form)
        self.edit_controls = [
            button('Refresh windows', self.refresh_windows),
            button('New workflow', self.new_workflow),
            button('Open Studio', self.record_state),
            button('Edit chains', self.edit_chains)]
        row = QHBoxLayout()
        for control in self.edit_controls:
            row.addWidget(control)
        layout.addLayout(row)
        self.live = QCheckBox('Allow real mouse and keyboard input (unchecked = dry run)')
        layout.addWidget(self.live)
        self.run_buttons = [button('Run workflow', lambda: self.start(False)),
                            button('Run chain', lambda: self.start(True))]
        row = QHBoxLayout()
        for control in self.run_buttons:
            row.addWidget(control)
        self.stop_button = button('STOP', self.stop)
        self.stop_button.setEnabled(False)
        row.addWidget(self.stop_button)
        layout.addLayout(row)
        self.status = QLabel('Ready. Hold F12 to stop a running session.')
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.refresh_windows()
        self.refresh_workflows()

    def refresh_windows(self):
        self.windows.clear()
        try:
            for info in list_windows():
                self.windows.addItem(f'{info.title} · PID {info.pid}', info)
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
        self.chains.clear()
        try:
            self.chains.addItems(list(read_chains(self.root)))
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
            folder = self.workflows.currentData()
            if folder is None:
                raise ValueError('Create or select a workflow first')
            frame, viewport = self.capture()
            saved = Viewport.from_manifest(json.loads((folder/'manifest.json').read_text(encoding='utf-8')))
            if saved != viewport:
                raise ValueError(f'Restore the recorded client size {saved.size[0]} × {saved.size[1]}')
            from .studio import OmniStudio
            info = self.windows.currentData()
            target = WindowsTarget(info)
            dialog = OmniStudio('', self.workflows.currentText(), self, base=self.root,
                                native_capture=lambda: target.capture().pixels)
            dialog.exec()
            self.refresh_workflows()
        except Exception as exc:
            QMessageBox.warning(self, 'Cannot capture state', str(exc))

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
            self.worker.decision.connect(self.status.setText)
            self.worker.finished.connect(self._finished)
            for control in [self.windows, self.workflows, self.chains, self.live,
                            *self.edit_controls, *self.run_buttons]:
                control.setEnabled(False)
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
