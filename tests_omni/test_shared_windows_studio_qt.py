"""The native entry point uses the original Studio, not a separate recorder."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import numpy as np
import pytest

QtWidgets = pytest.importorskip('PySide6.QtWidgets')
from omniflow.studio import OmniStudio
from omniflow.engine import OmniDetector
from omniflow.native_actions import NativeActionDialog
from omniflow.replay import replay_saved_captures
from swordx.detection import Viewport
from swordx.workflows import create_workflow, load_step


@pytest.fixture(scope='module')
def app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def test_original_studio_native_capture_edit_save_reopen(app, tmp_path, monkeypatch):
    viewport = Viewport('windows', (1200, 650))
    frame = np.full((650, 1200, 3), 25, np.uint8)
    frame[300:340, 800:860] = np.random.default_rng(25).integers(
        20, 235, (40, 60, 3), dtype=np.uint8)
    folder = create_workflow('Native', tmp_path, viewport=viewport)
    monkeypatch.setattr(QtWidgets.QMessageBox, 'warning',
                        lambda *args: pytest.fail(str(args[-1])))
    monkeypatch.setattr(QtWidgets.QMessageBox, 'information',
                        lambda *args: pytest.fail(str(args[-1])))
    studio = OmniStudio('', 'Native', base=tmp_path, native_capture=lambda: frame)
    studio._capture()
    assert studio.canvas.frame.shape == frame.shape
    assert studio.viewport == viewport
    studio.step_name.setText('Ready')
    studio.canvas.boxes[0] = (800, 300, 860, 340)
    studio.search_enabled.setChecked(True)
    studio.extra_chain = [{'kind': 'tap_match', 'button': 'right',
                           'repeat': {'interval_ms': 25, 'max_actions': 4}}]
    studio._save()
    assert studio.editing_key
    key = studio.editing_key
    assert OmniDetector(folder).detect(frame).key == key
    assert load_step(folder, key)[0]['action_chain'][0]['repeat']['max_actions'] == 4
    assert replay_saved_captures(folder)[0]['status'] == 'matched'
    assert studio._search_rect_option() == [0, 0, 1200, 650]
    editor = studio._action_editor(studio.extra_chain[0], frame)
    assert isinstance(editor, NativeActionDialog)
    assert editor.result_action()['repeat']['max_actions'] == 4
    assert editor.result_action()['button'] == 'right'
    editor.close()
    studio.close()
