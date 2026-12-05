"""Native Windows client capture and foreground-only input (no ADB)."""
from __future__ import annotations

import ctypes as ct
from ctypes import wintypes as wt
from contextlib import contextmanager
from dataclasses import dataclass
import os
import time

import numpy as np

from .desktop_repeat import InputAction, TargetUnavailable, WindowFrame

# ULONG_PTR must have pointer width on 64-bit Windows.
class MouseInput(ct.Structure):
    _fields_ = [('dx', wt.LONG), ('dy', wt.LONG), ('mouseData', wt.DWORD),
                ('dwFlags', wt.DWORD), ('time', wt.DWORD), ('dwExtraInfo', ct.c_size_t)]


class KeyInput(ct.Structure):
    _fields_ = [('wVk', wt.WORD), ('wScan', wt.WORD), ('dwFlags', wt.DWORD),
                ('time', wt.DWORD), ('dwExtraInfo', ct.c_size_t)]


class InputUnion(ct.Union):
    _fields_ = [('mi', MouseInput), ('ki', KeyInput)]


class NativeInput(ct.Structure):
    _anonymous_ = ('payload',)
    _fields_ = [('type', wt.DWORD), ('payload', InputUnion)]


@dataclass(frozen=True)
class WindowInfo:
    hwnd: int
    pid: int
    created: float
    window_class: str
    title: str

    @property
    def identity(self):
        return self.hwnd, self.pid, self.created, self.window_class


def _api():
    if os.name != 'nt':
        raise TargetUnavailable('Native Windows automation requires Windows')
    import win32gui
    import win32process
    import psutil
    return win32gui, win32process, psutil


@contextmanager
def _physical_pixels():
    """Keep native coordinates in physical pixels on mixed-DPI monitors."""
    user = ct.WinDLL('user32', use_last_error=True)
    set_context = user.SetThreadDpiAwarenessContext
    set_context.argtypes = [ct.c_void_p]
    set_context.restype = ct.c_void_p
    previous = set_context(ct.c_void_p(-4))  # PER_MONITOR_AWARE_V2
    if not previous:
        raise TargetUnavailable('Cannot establish physical-pixel DPI context')
    try:
        yield user
    finally:
        set_context(previous)


def _info(hwnd, gui, process, psutil):
    if not gui.IsWindow(hwnd) or not gui.IsWindowVisible(hwnd):
        raise TargetUnavailable('Window closed or hidden')
    _, pid = process.GetWindowThreadProcessId(hwnd)
    if pid == os.getpid():
        raise TargetUnavailable('Cannot automate OmniFlow itself')
    return WindowInfo(hwnd, pid, psutil.Process(pid).create_time(),
                      gui.GetClassName(hwnd), gui.GetWindowText(hwnd))


def list_windows() -> list[WindowInfo]:
    gui, process, psutil = _api()
    windows = []

    def visit(hwnd, _):
        try:
            info = _info(hwnd, gui, process, psutil)
            if info.title and not gui.IsIconic(hwnd):
                windows.append(info)
        except (TargetUnavailable, OSError, psutil.Error, gui.error):
            pass
        return True

    gui.EnumWindows(visit, None)
    return sorted(windows, key=lambda item: (item.title.casefold(), item.hwnd))


def _mouse(flags, x=0, y=0):
    return NativeInput(type=0, payload=InputUnion(mi=MouseInput(x, y, 0, flags, 0, 0)))


def _keyboard(key, up=False):
    # Extended keys require the extended flag; these include navigation keys.
    extended = 1 if key in (0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28,
                            0x2D, 0x2E, 0x5B, 0x5C, 0x6F, 0xA3, 0xA5) else 0
    return NativeInput(type=1, payload=InputUnion(
        ki=KeyInput(key, 0, extended | (2 if up else 0), 0, 0)))


def _send(user, events):
    send = user.SendInput
    send.argtypes = [wt.UINT, ct.POINTER(NativeInput), ct.c_int]
    send.restype = wt.UINT
    array = (NativeInput * len(events))(*events)
    count = send(len(events), array, ct.sizeof(NativeInput))
    if count != len(events):
        # If down was inserted but up was not, best-effort release only.
        if count == len(events) - 1:
            release = (NativeInput * 1)(events[-1])
            send(1, release, ct.sizeof(NativeInput))
        raise TargetUnavailable('Windows rejected or partially accepted input')


class WindowsTarget:
    """A selected HWND, bound to the original PID/process lifetime and class.

    Capture stays native size. Foreground input is never redirected by
    automatically activating another window. A focus/geometry change blocks
    input. Windows input injection cannot guarantee atomic focus ownership.
    """

    def __init__(self, info: WindowInfo):
        self.info = info
        self.gui, self.process, self.psutil = _api()

    def _rect(self, *, foreground=False):
        gui, hwnd = self.gui, self.info.hwnd
        try:
            current = _info(hwnd, gui, self.process, self.psutil)
            if current.identity != self.info.identity or gui.IsIconic(hwnd):
                raise TargetUnavailable('Window identity changed or window minimized')
            if foreground and gui.GetForegroundWindow() != hwnd:
                raise TargetUnavailable('Target is not foreground')
            x, y, w, h = gui.GetClientRect(hwnd)
            left, top = gui.ClientToScreen(hwnd, (x, y))
            right, bottom = gui.ClientToScreen(hwnd, (w, h))
            if not (0 < right - left and 0 < bottom - top
                    and (right - left) * (bottom - top) <= 16_000_000):
                raise TargetUnavailable('Invalid or oversized client area')
            return left, top, right, bottom
        except (OSError, self.psutil.Error, gui.error) as exc:
            raise TargetUnavailable('Window geometry unavailable') from exc

    def client_size(self) -> tuple[int, int]:
        """Read physical geometry without requiring an unobstructed image."""
        with _physical_pixels():
            left, top, right, bottom = self._rect()
            return right - left, bottom - top

    def _require_visible_client(self, rect, user):
        """Reject obscured/offscreen captures instead of recording another app."""
        vx, vy, vw, vh = (user.GetSystemMetrics(i) for i in (76, 77, 78, 79))
        left, top, right, bottom = rect
        if not (vx <= left < right <= vx + vw and vy <= top < bottom <= vy + vh):
            raise TargetUnavailable('Keep the entire target client area on screen')
        gui = self.gui
        seen = {self.info.hwnd}
        hwnd = self.info.hwnd
        try:
            for _ in range(1024):
                hwnd = gui.GetWindow(hwnd, 3)  # GW_HWNDPREV
                if not hwnd:
                    return
                if hwnd in seen:
                    break
                seen.add(hwnd)
                if not gui.IsWindowVisible(hwnd) or gui.IsIconic(hwnd):
                    continue
                x1, y1, x2, y2 = gui.GetWindowRect(hwnd)
                if max(x1, left) < min(x2, right) and max(y1, top) < min(y2, bottom):
                    raise TargetUnavailable(
                        'Target is covered by another window; bring it forward '
                        'or arrange Studio beside it')
        except TargetUnavailable:
            raise
        except (OSError, gui.error) as exc:
            raise TargetUnavailable('Could not verify visible target area') from exc
        raise TargetUnavailable('Window stacking changed; capture again')

    def capture(self) -> WindowFrame:
        from PIL import ImageGrab
        started = time.monotonic()
        with _physical_pixels() as user:
            rect = self._rect()
            self._require_visible_client(rect, user)
            try:
                # Visible desktop pixels at the physical client rectangle.
                # Never use cached/background HWND rendering as a fallback.
                image = ImageGrab.grab(bbox=rect, all_screens=True)
                pixels = np.asarray(image.convert('RGB'))[:, :, ::-1].copy()
            except (OSError, ValueError) as exc:
                raise TargetUnavailable('Window capture failed') from exc
            if self._rect() != rect:
                raise TargetUnavailable('Window moved or resized during capture')
            self._require_visible_client(rect, user)
            if (pixels.shape != (rect[3] - rect[1], rect[2] - rect[0], 3)
                    or not pixels.size or int(pixels.max()) == int(pixels.min())):
                raise TargetUnavailable('Window returned blank or invalid pixels')
        pixels.setflags(write=False)
        return WindowFrame(pixels, self.info.identity, rect, started)

    def dispatch(self, frame: WindowFrame, action: InputAction) -> None:
        with _physical_pixels() as user:
            rect = self._rect(foreground=True)
            if (frame.identity != self.info.identity or frame.rect != rect
                    or not 0 <= time.monotonic() - frame.captured_at <= 2):
                raise TargetUnavailable('Capture no longer authorizes input')
            if action.kind == 'click':
                x, y = action.point
                left, top, right, bottom = rect
                if not (0 <= x < right - left and 0 <= y < bottom - top):
                    raise TargetUnavailable('Click lies outside the captured client')
                point = (left + x, top + y)
                hit = self.gui.WindowFromPoint(point)
                if self.gui.GetAncestor(hit, 2) != self.info.hwnd:
                    raise TargetUnavailable('Click is covered by another window')
                vx, vy, vw, vh = (user.GetSystemMetrics(i) for i in (76, 77, 78, 79))
                if not (vw > 1 and vh > 1 and vx <= point[0] < vx + vw
                        and vy <= point[1] < vy + vh):
                    raise TargetUnavailable('Click is outside the virtual desktop')
                ax = round((point[0] - vx) * 65535 / (vw - 1))
                ay = round((point[1] - vy) * 65535 / (vh - 1))
                down, up = {'left': (2, 4), 'right': (8, 16), 'middle': (32, 64)}[action.button]
                events = [_mouse(0xC001, ax, ay), _mouse(down), _mouse(up)]
            else:
                events = [_keyboard(action.key), _keyboard(action.key, up=True)]
            if self._rect(foreground=True) != rect:
                raise TargetUnavailable('Target changed before input')
            self._require_visible_client(rect, user)
            _send(user, events)



class WindowsDevice:
    """Bridge the native target into the existing workflow runner.

    No Android operations are implemented. A failed or stale capture cannot
    authorize input, and the target itself rechecks window identity and focus.
    """
    target_kind = 'windows'

    def __init__(self, target, *, max_age_seconds: float = .5):
        if not 0 < max_age_seconds <= 2:
            raise ValueError('Invalid native capture freshness limit')
        self.target = target
        self.max_age = max_age_seconds
        self.frame = None

    def screenshot(self) -> np.ndarray:
        from swordx.adb import ADBError
        self.frame = None
        try:
            self.frame = self.target.capture()
        except TargetUnavailable as exc:
            raise ADBError(str(exc)) from exc
        return self.frame.pixels

    def _dispatch(self, action: InputAction) -> None:
        from swordx.adb import ADBError
        frame = self.frame
        if frame is None or not 0 <= time.monotonic() - frame.captured_at <= self.max_age:
            raise ADBError('Native input requires a fresh window capture')
        try:
            self.target.dispatch(frame, action)
        except TargetUnavailable as exc:
            self.frame = None
            raise ADBError(str(exc)) from exc

    def tap(self, x: int, y: int, *, button: str = 'left') -> None:
        self._dispatch(InputAction('click', (x, y), button=button))

    def keyevent(self, code: int) -> None:
        self._dispatch(InputAction('key', key=code))
