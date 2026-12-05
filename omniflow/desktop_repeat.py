"""Platform-independent, observation-gated repeated input.

The desktop workflow engine can use this primitive for fixed points, moving
image matches and keys. One observation authorizes at most one action.
"""
from dataclasses import dataclass
from math import isfinite
from time import monotonic
from typing import Callable, Protocol

import numpy as np


class TargetUnavailable(RuntimeError):
    """No trustworthy target or capture; do not issue input."""


@dataclass(frozen=True)
class WindowFrame:
    pixels: np.ndarray
    identity: tuple[int, int, float, str]
    rect: tuple[int, int, int, int]
    captured_at: float


@dataclass(frozen=True)
class InputAction:
    kind: str
    point: tuple[int, int] | None = None
    key: int | None = None
    button: str = 'left'

    def __post_init__(self):
        if self.kind == 'click':
            if (not isinstance(self.point, tuple) or len(self.point) != 2
                    or any(type(v) is not int or v < 0 for v in self.point)
                    or self.button not in ('left', 'right', 'middle')
                    or self.key is not None):
                raise ValueError('Invalid click action')
        elif self.kind == 'key':
            if type(self.key) is not int or not 1 <= self.key <= 254 or self.point is not None:
                raise ValueError('Invalid virtual-key action')
        else:
            raise ValueError('Unsupported desktop action')


class WindowTarget(Protocol):
    def capture(self) -> WindowFrame: ...
    def dispatch(self, frame: WindowFrame, action: InputAction) -> None: ...


class RepeatAction:
    """Non-blocking repeated action, stopped on the first failed observation.

    decide returns an action only while its positive conditions hold and
    stop conditions are absent. Each call starts with a new capture; there
    are no queued or catch-up clicks. The parent workflow owns re-arming.
    """

    def __init__(self, target: WindowTarget, decide: Callable[[WindowFrame], InputAction | None],
                 *, interval_ms: int = 50, max_actions: int = 0,
                 timeout_seconds: float = 0, max_age_seconds: float = .5,
                 allowed: Callable[[], bool] = lambda: True, clock=monotonic):
        if type(interval_ms) is not int or not 10 <= interval_ms <= 60000:
            raise ValueError('Interval must be 10–60000 milliseconds')
        if type(max_actions) is not int or max_actions < 0:
            raise ValueError('Action count must be a nonnegative integer')
        if (not isfinite(timeout_seconds) or timeout_seconds < 0
                or not isfinite(max_age_seconds) or not 0 < max_age_seconds <= 2):
            raise ValueError('Invalid repeat duration or capture freshness limit')
        self.target, self.decide = target, decide
        self.interval = interval_ms / 1000
        self.max_actions, self.timeout, self.max_age = max_actions, timeout_seconds, max_age_seconds
        self.allowed, self.clock = allowed, clock
        self.started = self.next_at = clock()
        self.count = 0
        self.reason: str | None = None

    def _permitted(self):
        if not self.allowed():
            self.reason = 'cancelled'
        elif self.timeout and self.clock() - self.started >= self.timeout:
            self.reason = 'timeout'
        return self.reason is None

    def step(self) -> bool:
        """Return True only if exactly one action was dispatched."""
        if self.reason is not None or not self._permitted() or self.clock() < self.next_at:
            return False
        try:
            started = self.clock()
            frame = self.target.capture()
            if not self._permitted():
                return False
            action = self.decide(frame)
            if not self._permitted():
                return False
            age = self.clock() - frame.captured_at
            if not started <= frame.captured_at or not 0 <= age <= self.max_age:
                self.reason = 'stale capture'
                return False
            if action is None:
                self.reason = 'condition changed'
                return False
            self.target.dispatch(frame, action)
        except TargetUnavailable:
            self.reason = 'target unavailable'
            return False
        self.count += 1
        self.next_at = self.clock() + self.interval
        if self.max_actions and self.count >= self.max_actions:
            self.reason = 'action limit'
        return True
