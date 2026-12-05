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


def repeat_parameters(value: dict) -> tuple[float, int, float]:
    """Return validated interval seconds, count limit and time limit."""
    if not isinstance(value, dict) or set(value) - {
            'interval_ms', 'max_actions', 'timeout_seconds'}:
        raise ValueError('Invalid repeat settings')
    interval = value.get('interval_ms', 50)
    count = value.get('max_actions', 0)
    timeout = value.get('timeout_seconds', 0)
    if type(interval) is not int or not 10 <= interval <= 60000:
        raise ValueError('Interval must be 10–60000 milliseconds')
    if type(count) is not int or not 0 <= count <= 100000:
        raise ValueError('Action count must be 0–100000')
    if type(timeout) not in (int, float) or not isfinite(timeout) or not 0 <= timeout <= 86400:
        raise ValueError('Repeat timeout must be 0–86400 seconds')
    return interval / 1000, count, float(timeout)


@dataclass
class RepeatBudget:
    interval: float
    limit: int
    timeout: float
    started: float
    next_at: float
    count: int = 0

    @classmethod
    def start(cls, settings: dict, now: float):
        return cls(*repeat_parameters(settings), now, now)

    def finished(self, now: float) -> str | None:
        if self.limit and self.count >= self.limit:
            return 'action limit'
        if self.timeout and now - self.started >= self.timeout:
            return 'timeout'
        return None

    def record(self, now: float):
        self.count += 1
        self.next_at = now + self.interval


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
        interval, count, timeout = repeat_parameters({
            'interval_ms': interval_ms, 'max_actions': max_actions,
            'timeout_seconds': timeout_seconds})
        if (type(max_age_seconds) not in (int, float) or
                not isfinite(max_age_seconds) or not 0 < max_age_seconds <= 2):
            raise ValueError('Invalid capture freshness limit')
        self.target, self.decide = target, decide
        self.interval = interval
        self.max_actions, self.timeout, self.max_age = count, timeout, max_age_seconds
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
