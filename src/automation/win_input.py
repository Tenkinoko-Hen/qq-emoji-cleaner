"""DPI-aware physical screen capture and Win32 mouse input helpers."""

from __future__ import annotations

import ctypes
import random
import threading
import time
from dataclasses import dataclass

import mss
import numpy as np

MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_WHEEL = 0x0800
WHEEL_DELTA = 120

# DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
_DPI_CONTEXT_V2 = ctypes.c_void_p(-4)
_dpi_initialized = False


@dataclass(slots=True, frozen=True)
class PhysicalRect:
    """Screen rectangle in physical device pixels."""

    x: int
    y: int
    width: int
    height: int

    @property
    def right(self) -> int:
        return self.x + self.width

    @property
    def bottom(self) -> int:
        return self.y + self.height

    @property
    def center(self) -> tuple[int, int]:
        return (self.x + self.width // 2, self.y + self.height // 2)


def ensure_dpi_aware() -> None:
    """Ensure the process uses Per-Monitor DPI Awareness v2 on Windows."""
    global _dpi_initialized
    if _dpi_initialized:
        return
    _dpi_initialized = True
    try:
        user32 = ctypes.windll.user32
        if hasattr(user32, "SetProcessDpiAwarenessContext"):
            user32.SetProcessDpiAwarenessContext(_DPI_CONTEXT_V2)
        elif hasattr(user32, "SetProcessDPIAware"):
            user32.SetProcessDPIAware()
    except Exception:
        pass


def get_virtual_screen_bounds() -> PhysicalRect:
    """Return the bounding box of the entire Windows virtual desktop in physical pixels."""
    ensure_dpi_aware()
    user32 = ctypes.windll.user32
    x = int(user32.GetSystemMetrics(76))  # SM_XVIRTUALSCREEN
    y = int(user32.GetSystemMetrics(77))  # SM_YVIRTUALSCREEN
    w = int(user32.GetSystemMetrics(78))  # SM_CXVIRTUALSCREEN
    h = int(user32.GetSystemMetrics(79))  # SM_CYVIRTUALSCREEN
    if w <= 0 or h <= 0:
        w = int(user32.GetSystemMetrics(0))
        h = int(user32.GetSystemMetrics(1))
        x, y = 0, 0
    return PhysicalRect(x=x, y=y, width=w, height=h)


def clamp_rect_to_screen(rect: PhysicalRect) -> PhysicalRect:
    """Clamp a rectangle to the virtual desktop bounds."""
    bounds = get_virtual_screen_bounds()
    x1 = max(bounds.x, rect.x)
    y1 = max(bounds.y, rect.y)
    x2 = min(bounds.right, rect.right)
    y2 = min(bounds.bottom, rect.bottom)
    return PhysicalRect(x=x1, y=y1, width=max(1, x2 - x1), height=max(1, y2 - y1))


def capture_region_bgr(rect: PhysicalRect) -> np.ndarray:
    """Capture a physical pixel screen rectangle as a BGR numpy array."""
    ensure_dpi_aware()
    clamped = clamp_rect_to_screen(rect)
    monitor = {
        "left": clamped.x,
        "top": clamped.y,
        "width": clamped.width,
        "height": clamped.height,
    }
    with mss.mss() as sct:
        shot = sct.grab(monitor)
        arr = np.asarray(shot, dtype=np.uint8)
        # mss returns BGRA
        return arr[:, :, :3].copy()


def _interruptible_sleep(seconds: float, stop_event: threading.Event | None) -> bool:
    """Sleep in small chunks, returning False immediately if stop_event is set."""
    if seconds <= 0:
        return not (stop_event and stop_event.is_set())
    if stop_event is None:
        time.sleep(seconds)
        return True
    deadline = time.monotonic() + seconds
    while True:
        if stop_event.is_set():
            return False
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return True
        time.sleep(min(0.03, remaining))


def move_cursor(x: int, y: int) -> None:
    """Move cursor to physical screen coordinates (x, y)."""
    ensure_dpi_aware()
    ctypes.windll.user32.SetCursorPos(int(x), int(y))


def left_click(
    x: int,
    y: int,
    stop_event: threading.Event | None = None,
    jitter: int = 2,
) -> bool:
    """Move to (x, y) with subtle jitter and perform a physical left click."""
    if stop_event and stop_event.is_set():
        return False
    jx = x + random.randint(-jitter, jitter) if jitter > 0 else x
    jy = y + random.randint(-jitter, jitter) if jitter > 0 else y
    move_cursor(jx, jy)
    if not _interruptible_sleep(random.uniform(0.03, 0.06), stop_event):
        return False
    user32 = ctypes.windll.user32
    user32.mouse_event(MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
    time.sleep(random.uniform(0.025, 0.05))
    user32.mouse_event(MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
    return True


def right_click(
    x: int,
    y: int,
    stop_event: threading.Event | None = None,
    jitter: int = 2,
) -> bool:
    """Move to (x, y) with subtle jitter and perform a physical right click."""
    if stop_event and stop_event.is_set():
        return False
    jx = x + random.randint(-jitter, jitter) if jitter > 0 else x
    jy = y + random.randint(-jitter, jitter) if jitter > 0 else y
    move_cursor(jx, jy)
    if not _interruptible_sleep(random.uniform(0.03, 0.06), stop_event):
        return False
    user32 = ctypes.windll.user32
    user32.mouse_event(MOUSEEVENTF_RIGHTDOWN, 0, 0, 0, 0)
    time.sleep(random.uniform(0.025, 0.05))
    user32.mouse_event(MOUSEEVENTF_RIGHTUP, 0, 0, 0, 0)
    return True


def right_click_here(stop_event: threading.Event | None = None) -> bool:
    """Perform a physical right click at the current cursor position without moving."""
    if stop_event and stop_event.is_set():
        return False
    ensure_dpi_aware()
    user32 = ctypes.windll.user32
    user32.mouse_event(MOUSEEVENTF_RIGHTDOWN, 0, 0, 0, 0)
    time.sleep(random.uniform(0.025, 0.05))
    user32.mouse_event(MOUSEEVENTF_RIGHTUP, 0, 0, 0, 0)
    return True


def scroll_wheel(
    x: int,
    y: int,
    notches: int = -3,
    stop_event: threading.Event | None = None,
) -> bool:
    """Scroll mouse wheel at (x, y). Negative notches scroll down."""
    if stop_event and stop_event.is_set():
        return False
    move_cursor(x, y)
    if not _interruptible_sleep(0.04, stop_event):
        return False
    user32 = ctypes.windll.user32
    step = -1 if notches < 0 else 1
    for _ in range(abs(notches)):
        if stop_event and stop_event.is_set():
            return False
        user32.mouse_event(MOUSEEVENTF_WHEEL, 0, 0, step * WHEEL_DELTA, 0)
        if not _interruptible_sleep(0.035, stop_event):
            return False
    return True
