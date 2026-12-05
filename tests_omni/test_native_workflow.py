"""Native viewport, shared recognition, gated repeat and input adapter."""
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from omniflow.desktop_repeat import WindowFrame, TargetUnavailable
from omniflow.engine import OmniDetector, OmniRunner, WorkflowError, validate_action
from omniflow.windows_target import WindowsDevice
from swordx.adb import ADBError
from swordx.detection import Viewport
from swordx.workflows import create_workflow, load_step, record_step


class FakeWindow:
    def __init__(self, image):
        self.image = image
        self.captures = 0
        self.actions = []
        self.available = True

    def capture(self):
        if not self.available:
            raise TargetUnavailable('Window closed')
        self.captures += 1
        h, w = self.image.shape[:2]
        return WindowFrame(self.image.copy(), (1, 2, 3., 'Test'),
                           (20, 30, 20+w, 30+h), time.monotonic())

    def dispatch(self, frame, action):
        self.actions.append((self.captures, action))


class NativeWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.viewport = Viewport('windows', (1200, 650))
        self.folder = create_workflow('Desktop', Path(self.tmp.name), viewport=self.viewport)
        self.image = np.full((650, 1200, 3), 20, np.uint8)
        self.icon = np.random.default_rng(8).integers(20, 235, (40, 60, 3), np.uint8)
        self.image[300:340, 800:860] = self.icon
        self.window = FakeWindow(self.image)
        self.device = WindowsDevice(self.window)

    def record(self, step, *, moving=False):
        return record_step(self.folder, 'Ready', self.image, [(800, 300, 860, 340)],
                           action_chain=[step], search_rect=[0, 0, 1200, 650] if moving else None)

    def test_native_geometry_saved_and_loaded_without_resizing(self):
        key = self.record({'kind': 'tap', 'point': [830, 320]})
        _, boxes, _, screenshot = load_step(self.folder, key)
        self.assertEqual(boxes, [(800, 300, 860, 340)])
        self.assertEqual(screenshot.shape, self.image.shape)
        detector = OmniDetector(self.folder)
        with patch('omniflow.engine.normalize') as resize:
            self.assertEqual(detector.detect(self.image).key, key)
            resize.assert_not_called()
        runner = OmniRunner(self.device, self.folder, '')
        runner.step(1)
        runner.step(2)
        self.assertEqual(self.window.actions[0][1].point, (830, 320))

    def test_repeat_moves_only_on_fresh_frames_and_stops_on_condition_loss(self):
        self.record({'kind': 'tap_match', 'button': 'right',
                     'repeat': {'interval_ms': 10, 'max_actions': 3}}, moving=True)
        moved = np.full_like(self.image, 20)
        moved[100:140, 1000:1060] = self.icon
        self.window.image = moved
        runner = OmniRunner(self.device, self.folder, '')
        runner.step(1)
        self.assertEqual(self.window.actions, [])
        runner.step(2)
        runner.step(3)
        self.assertEqual(len(self.window.actions), 2)
        self.assertEqual([a.point for _, a in self.window.actions], [(1030, 120)] * 2)
        self.assertTrue(all(a.button == 'right' for _, a in self.window.actions))
        self.assertEqual(len({capture for capture, _ in self.window.actions}), 2)
        self.window.image = np.zeros_like(self.image)
        runner.step(4)
        runner.step(5)
        self.assertEqual(len(self.window.actions), 2)

    def test_repeat_key_count_and_interval(self):
        self.record({'kind': 'key', 'code': 65,
                     'repeat': {'interval_ms': 1000, 'max_actions': 2}})
        runner = OmniRunner(self.device, self.folder, '')
        runner.step(1)
        runner.step(2)
        runner.step(2.1)
        self.assertEqual(len(self.window.actions), 1)
        runner.step(4)
        runner.step(6)
        self.assertEqual([a.key for _, a in self.window.actions], [65, 65])

    def test_native_resize_maps_recognized_point_and_reconfirms(self):
        self.record({'kind': 'tap', 'point': [830, 320]})
        with self.assertRaises(WorkflowError):
            OmniRunner(self.window, self.folder, '')
        runner = OmniRunner(self.device, self.folder, '')
        runner.step(1)
        # Same content at a different resolution: confirmation must restart,
        # then click the scaled physical point rather than the recorded pixels.
        self.window.image = self.image.repeat(2, axis=0).repeat(2, axis=1)
        runner.step(2)
        self.assertFalse(self.window.actions)
        runner.step(3)
        self.assertEqual(self.window.actions[0][1].point, (1660, 640))
        self.window.image = np.zeros((650, 800, 3), np.uint8)
        runner.step(4)
        runner.step(5)
        self.assertEqual(len(self.window.actions), 1)

    def test_native_nonuniform_scale_uses_both_dimensions(self):
        self.record({'kind': 'tap', 'point': [830, 320]})
        self.window.image = self.image.repeat(2, axis=1)
        runner = OmniRunner(self.device, self.folder, '')
        runner.step(1)
        runner.step(2)
        self.assertEqual(self.window.actions[0][1].point, (1660, 320))

    def test_adapter_cannot_reuse_failed_capture(self):
        self.device.screenshot()
        self.window.available = False
        with self.assertRaises(ADBError):
            self.device.screenshot()
        with self.assertRaises(ADBError):
            self.device.tap(1, 1)
        self.assertFalse(self.window.actions)

    def test_native_action_validation(self):
        for action in ({'kind': 'key'}, {'kind': 'tap', 'point': [1300, 1]},
                       {'kind': 'tap', 'point': [1, 1], 'repeat': {'interval_ms': 0}},
                       {'kind': 'tap_match', 'point': [1, 1]},
                       {'kind': 'tap', 'point': [1, 1], 'button': 'wrong'},
                       {'kind': 'drag', 'start': [1, 1], 'end': [2, 2]}):
            with self.subTest(action=action), self.assertRaises(WorkflowError):
                validate_action(action, self.viewport)
        with self.assertRaises(WorkflowError):
            validate_action({'kind': 'tap', 'point': [1, 1], 'repeat': {}})


if __name__ == '__main__':
    unittest.main()
