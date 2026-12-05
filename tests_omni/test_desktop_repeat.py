import unittest

import numpy as np

from omniflow.desktop_repeat import InputAction, RepeatAction, TargetUnavailable, WindowFrame


class FakeTarget:
    def __init__(self, clock):
        self.clock = clock
        self.captures = 0
        self.actions = []
        self.valid = True

    def capture(self):
        self.captures += 1
        if not self.valid:
            raise TargetUnavailable('closed')
        return WindowFrame(np.zeros((5, 8, 3), np.uint8), (1, 2, 3., 'test'),
                           (10, 10, 18, 15), self.clock())

    def dispatch(self, frame, action):
        self.actions.append(action)


class RepeatTests(unittest.TestCase):
    def setUp(self):
        self.now = 10.
        self.target = FakeTarget(lambda: self.now)
        self.action = InputAction('click', (1, 2))
        self.match = True

    def repeat(self, **kwargs):
        return RepeatAction(self.target, lambda _: self.action if self.match else None,
                            clock=lambda: self.now, **kwargs)

    def test_each_click_requires_new_frame_and_stop_condition(self):
        repeat = self.repeat(interval_ms=10)
        self.assertTrue(repeat.step())
        self.assertFalse(repeat.step())
        self.now += .02
        self.assertTrue(repeat.step())
        self.match = False
        self.now += .02
        self.assertFalse(repeat.step())
        self.assertEqual(repeat.reason, 'condition changed')
        self.match = True
        self.now += 1
        self.assertFalse(repeat.step())
        self.assertEqual(self.target.captures, 3)
        self.assertEqual(len(self.target.actions), 2)

    def test_no_catchup_and_count_limit(self):
        repeat = self.repeat(max_actions=2)
        repeat.step()
        self.now += 100
        self.assertTrue(repeat.step())
        self.assertFalse(repeat.step())
        self.assertEqual(repeat.reason, 'action limit')
        self.assertEqual(len(self.target.actions), 2)

    def test_timeout_and_target_loss(self):
        repeat = self.repeat(timeout_seconds=1)
        self.now += 1
        self.assertFalse(repeat.step())
        self.assertEqual(self.target.captures, 0)
        self.assertEqual(repeat.reason, 'timeout')
        repeat = self.repeat()
        self.target.valid = False
        self.assertFalse(repeat.step())
        self.assertEqual(repeat.reason, 'target unavailable')

    def test_stale_observation_and_cancel_after_detection(self):
        def slow(_):
            self.now += 1
            return self.action
        repeat = RepeatAction(self.target, slow, clock=lambda: self.now)
        self.assertFalse(repeat.step())
        self.assertEqual(repeat.reason, 'stale capture')
        active = [True]
        def cancel(_):
            active[0] = False
            return self.action
        repeat = RepeatAction(self.target, cancel, allowed=lambda: active[0],
                              clock=lambda: self.now)
        self.assertFalse(repeat.step())
        self.assertEqual(repeat.reason, 'cancelled')
        self.assertEqual(self.target.actions, [])

    def test_moving_match_uses_latest_point_and_key_can_repeat(self):
        def decide(frame):
            return InputAction('click', (self.target.captures, 2))
        repeat = RepeatAction(self.target, decide, interval_ms=10, clock=lambda: self.now)
        repeat.step()
        self.now += .02
        repeat.step()
        self.assertEqual([a.point for a in self.target.actions], [(1, 2), (2, 2)])
        self.action = InputAction('key', key=65)
        repeat = self.repeat(max_actions=1)
        self.assertTrue(repeat.step())
        self.assertEqual(self.target.actions[-1].key, 65)

    def test_invalid_input_and_limits(self):
        for kwargs in ({'interval_ms': 0}, {'max_actions': -1}, {'timeout_seconds': float('nan')}):
            with self.assertRaises(ValueError):
                self.repeat(**kwargs)
        with self.assertRaises(ValueError):
            InputAction('click', (-1, 0))
        with self.assertRaises(ValueError):
            InputAction('key', key=256)


if __name__ == '__main__':
    unittest.main()
