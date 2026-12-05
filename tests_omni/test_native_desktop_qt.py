"""Offscreen native authoring regression. Never touches Windows input."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import numpy as np
import pytest

QtWidgets = pytest.importorskip('PySide6.QtWidgets')
from omniflow.desktop_ui import NativeActionDialog, NativeStateDialog
from omniflow.studio import ZoneCaptureDialog
from omniflow.engine import OmniDetector
from swordx.detection import Viewport
from swordx.workflows import create_workflow


@pytest.fixture(scope='module')
def app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def test_landscape_native_picker_and_repeat_action(app):
    viewport = Viewport('windows', (1200, 650))
    frame = np.zeros((650, 1200, 3), np.uint8)
    picker = ZoneCaptureDialog(frame, 'region', initial=[800, 300, 860, 340],
                               viewport=viewport)
    assert picker.result_selection() == [800, 300, 860, 340]
    assert picker.canvas.frame_size == (1200, 650)
    action = NativeActionDialog(frame, viewport)
    action.point = [830, 320]
    action.mouse.setCurrentText('right')
    action.repeat.setChecked(True)
    action.interval.setValue(25)
    action.count.setValue(4)
    assert action.result_action() == {
        'kind': 'tap', 'point': [830, 320], 'button': 'right',
        'repeat': {'interval_ms': 25, 'max_actions': 4, 'timeout_seconds': 0}}
    action.close()
    picker.close()


def test_native_state_save_and_detect(app, tmp_path, monkeypatch):
    viewport = Viewport('windows', (1200, 650))
    frame = np.full((650, 1200, 3), 20, np.uint8)
    frame[300:340, 800:860] = np.random.default_rng(12).integers(
        20, 235, (40, 60, 3), np.uint8)
    folder = create_workflow('Native', tmp_path, viewport=viewport)
    dialog = NativeStateDialog(folder, frame, viewport)
    dialog.name.setText('Ready')
    dialog.box = [800, 300, 860, 340]
    dialog.actions = [{'kind': 'tap', 'point': [830, 320]}]

    def fail(*args):
        pytest.fail(str(args[-1]))

    monkeypatch.setattr(QtWidgets.QMessageBox, 'warning', fail)
    dialog.accept()
    assert dialog.result() == QtWidgets.QDialog.Accepted
    assert OmniDetector(folder).detect(frame).label == 'Ready'
    dialog.close()
