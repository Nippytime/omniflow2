"""No real input in CI: verify native dispatch gating with mocked Win32 calls."""
import ctypes
import sys
import time
import unittest
from contextlib import nullcontext
from unittest.mock import Mock, patch

import numpy as np

from omniflow.desktop_repeat import InputAction, TargetUnavailable, WindowFrame
from omniflow.windows_target import NativeInput, WindowInfo, WindowsTarget


class NativeTargetTests(unittest.TestCase):
    def setUp(self):
        self.info = WindowInfo(17, 23, 42., 'Sample', 'Test window')
        self.gui = Mock()
        self.gui.error = RuntimeError
        self.gui.IsWindow.return_value = True
        self.gui.IsWindowVisible.return_value = True
        self.gui.IsIconic.return_value = False
        self.gui.GetForegroundWindow.return_value = 17
        self.gui.GetClassName.return_value = 'Sample'
        self.gui.GetWindowText.return_value = 'Test window'
        self.gui.GetClientRect.return_value = (0, 0, 100, 60)
        self.gui.ClientToScreen.side_effect = lambda hwnd, point: (point[0] + 10, point[1] + 20)
        self.gui.WindowFromPoint.return_value = 99
        self.gui.GetAncestor.return_value = 17
        process = Mock()
        process.GetWindowThreadProcessId.return_value = (1, 23)
        psutil = Mock()
        psutil.Error = RuntimeError
        psutil.Process.return_value.create_time.return_value = 42.
        with patch('omniflow.windows_target._api', return_value=(self.gui, process, psutil)):
            self.target = WindowsTarget(self.info)
        self.user = Mock()
        self.user.GetSystemMetrics.side_effect = {76: -100, 77: 0, 78: 2000, 79: 1200}.__getitem__
        self.frame = WindowFrame(np.zeros((60, 100, 3), np.uint8),
                                 self.info.identity, (10, 20, 110, 80), time.monotonic())
        context = patch('omniflow.windows_target._physical_pixels',
                        side_effect=lambda: nullcontext(self.user))
        self.addCleanup(context.stop)
        context.start()
        send = patch('omniflow.windows_target._send')
        self.send = send.start()
        self.addCleanup(send.stop)

    def test_fresh_click_dispatches_one_balanced_batch(self):
        self.target.dispatch(self.frame, InputAction('click', (10, 10)))
        events = self.send.call_args.args[1]
        self.assertEqual([e.mi.dwFlags for e in events], [0xC001, 2, 4])

    def test_keyboard_dispatches_balanced_events(self):
        self.target.dispatch(self.frame, InputAction('key', key=65))
        events = self.send.call_args.args[1]
        self.assertEqual([e.ki.dwFlags for e in events], [0, 2])
        self.assertEqual([e.ki.wVk for e in events], [65, 65])

    def test_foreground_loss_blocks_input(self):
        self.gui.GetForegroundWindow.return_value = 18
        with self.assertRaises(TargetUnavailable):
            self.target.dispatch(self.frame, InputAction('key', key=65))
        self.send.assert_not_called()

    def test_resize_blocks_input(self):
        self.gui.GetClientRect.return_value = (0, 0, 120, 60)
        with self.assertRaises(TargetUnavailable):
            self.target.dispatch(self.frame, InputAction('click', (1, 1)))
        self.send.assert_not_called()

    def test_occlusion_blocks_click(self):
        self.gui.GetAncestor.return_value = 18
        with self.assertRaises(TargetUnavailable):
            self.target.dispatch(self.frame, InputAction('click', (1, 1)))
        self.send.assert_not_called()

    def test_old_frame_blocks_input(self):
        stale = WindowFrame(self.frame.pixels, self.frame.identity, self.frame.rect,
                            time.monotonic() - 3)
        with self.assertRaises(TargetUnavailable):
            self.target.dispatch(stale, InputAction('key', key=65))
        self.send.assert_not_called()

    @unittest.skipUnless(sys.platform == 'win32', 'Win32 ABI only')
    def test_input_abi_size(self):
        self.assertEqual(ctypes.sizeof(NativeInput),
                         40 if ctypes.sizeof(ctypes.c_void_p) == 8 else 28)


if __name__ == '__main__':
    unittest.main()
