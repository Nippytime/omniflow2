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



def test_create_empty_workflow_enables_recording_controls(app, tmp_path, monkeypatch):
    """Regression: an empty draft may emit no Qt change signals on selection."""
    frame = np.full((650, 1200, 3), 25, np.uint8)
    frame[300:340, 800:860] = 100
    studio = OmniStudio('', '', base=tmp_path, native_capture=lambda: frame)
    try:
        assert studio._folder() is None
        assert not studio.new_state_button.isEnabled()
        assert not studio.capture_button.isEnabled()
        assert not studio.step_name.isEnabled()
        monkeypatch.setattr(QtWidgets.QInputDialog, 'getText',
                            lambda *args, **kwargs: ('New desktop workflow', True))
        monkeypatch.setattr(QtWidgets.QMessageBox, 'warning',
                            lambda *args: pytest.fail(str(args[-1])))
        studio._new_workflow()
        assert studio.workflows.currentText() == 'New desktop workflow'
        assert studio._folder() is not None
        assert studio.steps.count() == 0
        assert not studio._dirty
        for control in (studio.new_state_button, studio.capture_button,
                        studio.step_name, studio.import_screenshot_button,
                        studio.tabs, studio.done_button):
            assert control.isEnabled(), control.objectName()
        assert not studio.delete_button.isEnabled()
        assert not studio.save.isEnabled()
        studio.new_state_button.click()
        studio.capture_button.click()
        assert studio.canvas.frame.shape == frame.shape
        studio.step_name.setText('First screen')
        assert studio.save.isEnabled()
        # Clearing the draft must also restore the correct save/delete state.
        monkeypatch.setattr(QtWidgets.QMessageBox, 'question',
                            lambda *args, **kwargs: QtWidgets.QMessageBox.Yes)
        studio.new_state_button.click()
        assert studio.new_state_button.isEnabled()
        assert studio.capture_button.isEnabled()
        assert not studio.save.isEnabled()
        studio.workflows.setCurrentIndex(0)
        assert studio._folder() is None
        assert not studio.capture_button.isEnabled()
        assert not studio.step_name.isEnabled()
        studio.workflows.setCurrentIndex(1)
        assert studio.capture_button.isEnabled()
        assert studio.step_name.isEnabled()
    finally:
        studio.close()



def test_live_preview_is_separate_and_capture_maps_resized_client(app, tmp_path, monkeypatch):
    original = np.full((325, 600, 3), 25, np.uint8)
    original[100:150, 200:260] = 150
    current = [original]
    folder = create_workflow('Live workflow', tmp_path, viewport=Viewport('windows', (600, 325)))
    studio = OmniStudio('', 'Live workflow', base=tmp_path, native_capture=lambda: current[0])
    try:
        studio._capture()
        studio.canvas.boxes[0] = (200, 100, 260, 150)
        before = studio.canvas.frame.copy()
        current[0] = original.repeat(2, axis=0).repeat(2, axis=1)
        current[0][40:60, 80:100] = 225
        studio.show()
        studio.live_capture.setChecked(True)
        assert studio.live_timer.isActive()
        assert studio.live_preview.pixmap() is not None
        np.testing.assert_array_equal(studio.canvas.frame, before)
        studio.capture_button.click()
        assert not studio.live_timer.isActive()
        assert studio.canvas.frame.shape == original.shape
        assert studio.canvas.frame[25, 45, 0] == 225
        studio._schedule_capture()
        assert studio.delayed_capture.isActive()
        studio._new_state(confirm=False)
        assert not studio.delayed_capture.isActive()
    finally:
        monkeypatch.setattr(QtWidgets.QMessageBox, 'question',
                            lambda *args, **kwargs: QtWidgets.QMessageBox.Yes)
        studio.close()



def test_new_workflow_does_not_capture_covered_application(app, tmp_path, monkeypatch):
    def covered():
        pytest.fail('Workflow creation should read geometry, not screen pixels')

    studio = OmniStudio('', '', base=tmp_path, native_capture=covered,
                        native_size=lambda: (1600, 900))
    try:
        monkeypatch.setattr(QtWidgets.QInputDialog, 'getText',
                            lambda *args, **kwargs: ('Covered app', True))
        studio._new_workflow()
        assert studio.viewport == Viewport('windows', (1600, 900))
        assert studio.capture_button.isEnabled()
        assert studio.delayed_button.isEnabled()
    finally:
        studio.close()
