"""Windows action editor used inside the shared Workflow Studio."""
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QFormLayout, QMessageBox, QPushButton, QSpinBox)
from .engine import validate_action
from .studio import ZoneCaptureDialog


class NativeActionDialog(QDialog):
    def __init__(self, frame, viewport, parent=None, *, initial=None):
        super().__init__(parent)
        self.frame, self.viewport = frame, viewport
        initial = initial or {}
        self.point = initial.get('point')
        self.setWindowTitle('Windows action')
        form = QFormLayout(self)
        self.kind = QComboBox()
        for title, kind in [('Click a location', 'tap'), ('Click found image', 'tap_match'),
                            ('Double click', 'double_tap'), ('Press a key', 'key'),
                            ('Wait', 'wait'), ('Count completed run', 'count_run')]:
            self.kind.addItem(title, kind)
        form.addRow('Action', self.kind)
        self.pick = QPushButton('Select target on screenshot' if self.point is None else 'Target selected — change')
        self.pick.clicked.connect(self._pick)
        form.addRow('Location', self.pick)
        self.mouse = QComboBox()
        self.mouse.addItems(['left', 'right', 'middle'])
        form.addRow('Mouse button', self.mouse)
        self.key = QComboBox()
        for title, code in [('Enter', 13), ('Space', 32), ('Tab', 9), ('Escape', 27),
                            ('Backspace', 8), ('Left', 37), ('Up', 38), ('Right', 39),
                            ('Down', 40), *[(chr(i), i) for i in range(65, 91)],
                            *[(chr(i), i) for i in range(48, 58)],
                            *[(f'F{i}', 111+i) for i in range(1, 13)]]:
            self.key.addItem(title, code)
        form.addRow('Key', self.key)
        self.wait = QSpinBox()
        self.wait.setRange(0, 86400)
        self.wait.setValue(1)
        form.addRow('Wait seconds', self.wait)
        self.repeat = QCheckBox('Repeat while recognition still matches')
        form.addRow(self.repeat)
        self.interval = QSpinBox()
        self.interval.setRange(10, 60000)
        self.interval.setValue(50)
        form.addRow('Repeat interval (ms)', self.interval)
        self.count = QSpinBox()
        self.count.setRange(0, 100000)
        form.addRow('Maximum actions (0 = unlimited)', self.count)
        self.timeout = QSpinBox()
        self.timeout.setRange(0, 86400)
        form.addRow('Maximum seconds (0 = unlimited)', self.timeout)
        self.kind.setCurrentIndex(max(0, self.kind.findData(initial.get('kind', 'tap'))))
        self.mouse.setCurrentText(initial.get('button', 'left'))
        code = initial.get('code', 13)
        if self.key.findData(code) < 0:
            self.key.addItem(f'Virtual key {code}', code)
        self.key.setCurrentIndex(self.key.findData(code))
        self.wait.setValue(round(initial.get('seconds', 1)))
        repeat = initial.get('repeat', {})
        self.repeat.setChecked('repeat' in initial)
        self.interval.setValue(repeat.get('interval_ms', 50))
        self.count.setValue(repeat.get('max_actions', 0))
        self.timeout.setValue(round(repeat.get('timeout_seconds', 0)))
        self.kind.currentIndexChanged.connect(self._visibility)
        self.repeat.toggled.connect(self._visibility)
        self._visibility()
        controls = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        controls.accepted.connect(self.accept)
        controls.rejected.connect(self.reject)
        form.addRow(controls)

    def _visibility(self, *_):
        kind = self.kind.currentData()
        self.pick.setEnabled(self.frame is not None and kind in ('tap', 'double_tap'))
        self.mouse.setEnabled(kind in ('tap', 'tap_match', 'double_tap'))
        self.key.setEnabled(kind == 'key')
        self.wait.setEnabled(kind == 'wait')
        repeatable = kind in ('tap', 'tap_match', 'key')
        self.repeat.setEnabled(repeatable)
        for control in (self.interval, self.count, self.timeout):
            control.setEnabled(repeatable and self.repeat.isChecked())

    def _pick(self):
        dialog = ZoneCaptureDialog(self.frame, 'point', initial=self.point,
                                   parent=self, viewport=self.viewport)
        if dialog.exec() == QDialog.Accepted:
            self.point = dialog.result_selection()
            self.pick.setText('Target selected — change')

    def result_action(self):
        kind = self.kind.currentData()
        action = {'kind': kind}
        if kind in ('tap', 'double_tap'):
            if self.point is None:
                raise ValueError('Select a target location first')
            action['point'] = self.point
        if kind in ('tap', 'tap_match', 'double_tap'):
            action['button'] = self.mouse.currentText()
        elif kind == 'key':
            action['code'] = self.key.currentData()
        elif kind == 'wait':
            action['seconds'] = self.wait.value()
        if kind in ('tap', 'tap_match', 'key') and self.repeat.isChecked():
            action['repeat'] = {'interval_ms': self.interval.value(),
                                'max_actions': self.count.value(),
                                'timeout_seconds': self.timeout.value()}
        validate_action(action, self.viewport)
        return action

    def accept(self):
        try:
            self.result_action()
        except ValueError as exc:
            QMessageBox.warning(self, 'Invalid action', str(exc))
            return
        super().accept()


