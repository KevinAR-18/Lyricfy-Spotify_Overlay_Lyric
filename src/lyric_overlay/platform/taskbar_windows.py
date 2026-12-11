"""Conservative native taskbar bounds. Never guess the Start button position."""
from __future__ import annotations

import sys

from PySide6.QtCore import QRect
from PySide6.QtWidgets import QApplication

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    class _MonitorInfoEx(ctypes.Structure):
        _fields_ = [
            ("size", wintypes.DWORD),
            ("monitor", wintypes.RECT),
            ("work", wintypes.RECT),
            ("flags", wintypes.DWORD),
            ("device", wintypes.WCHAR * 32),
        ]

    _ENUM_CALLBACK = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    _USER32 = ctypes.windll.user32
    _USER32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
    _USER32.MonitorFromWindow.restype = wintypes.HANDLE
    _USER32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    _USER32.GetWindowRect.restype = wintypes.BOOL
    _USER32.IsWindowVisible.argtypes = [wintypes.HWND]
    _USER32.IsWindowVisible.restype = wintypes.BOOL
    _USER32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _USER32.GetClassNameW.restype = ctypes.c_int
    _USER32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_MonitorInfoEx)]
    _USER32.GetMonitorInfoW.restype = wintypes.BOOL
    _USER32.EnumWindows.argtypes = [_ENUM_CALLBACK, wintypes.LPARAM]
    _USER32.EnumWindows.restype = wintypes.BOOL
    _USER32.EnumChildWindows.argtypes = [wintypes.HWND, _ENUM_CALLBACK, wintypes.LPARAM]
    _USER32.EnumChildWindows.restype = wintypes.BOOL
else:
    ctypes = None  # type: ignore[assignment]
    wintypes = None  # type: ignore[assignment]
    _MonitorInfoEx = None
    _ENUM_CALLBACK = None
    _USER32 = None

_TASKBAR_CLASSES = frozenset({"Shell_TrayWnd", "Shell_SecondaryTrayWnd"})
_START_CLASSES = frozenset({"start", "startbutton"})
_OCCUPIED_CLASSES = frozenset({"TrayButton", "TrayDummySearchControl", "DynamicContent1", "DynamicContent2"})


def taskbar_left_area(screen) -> QRect | None:
    if sys.platform != "win32" or _USER32 is None:
        return None

    user = _USER32
    name_buf = ctypes.create_unicode_buffer(256)
    candidates: list[int] = []

    def inspect(hwnd, _):
        if user.GetClassNameW(hwnd, name_buf, 256):
            if name_buf.value in _TASKBAR_CLASSES and user.IsWindowVisible(hwnd):
                candidates.append(hwnd)
        return True

    user.EnumWindows(_ENUM_CALLBACK(inspect), 0)
    logical = screen.geometry()
    ratio = screen.devicePixelRatio()
    single_screen = len(QApplication.screens()) == 1
    margin = round(8 * ratio)

    for hwnd in candidates:
        info = _MonitorInfoEx()
        info.size = ctypes.sizeof(info)
        if not user.GetMonitorInfoW(user.MonitorFromWindow(hwnd, 2), ctypes.byref(info)):
            continue
        monitor = info.monitor
        # Match physical monitor origin/size to Qt's logical monitor.
        if abs((monitor.right - monitor.left) / ratio - logical.width()) > 2:
            continue
        # Some Qt backends report the EDID model rather than \\.\DISPLAYn.
        origin_matches = (
            abs(monitor.left / ratio - logical.x()) <= 2
            and abs(monitor.top / ratio - logical.y()) <= 2
        )
        if info.device != screen.name() and not (single_screen or origin_matches):
            continue

        bar = wintypes.RECT()
        if not user.GetWindowRect(hwnd, ctypes.byref(bar)):
            continue
        if bar.bottom - bar.top > bar.right - bar.left:
            continue

        starts: list[int] = []
        occupied: list[tuple[int, int]] = []
        child_rect = wintypes.RECT()

        def child(child_hwnd, _):
            if not user.IsWindowVisible(child_hwnd):
                return True
            if user.GetClassNameW(child_hwnd, name_buf, 256) and user.GetWindowRect(child_hwnd, ctypes.byref(child_rect)):
                cls = name_buf.value
                if cls.lower() in _START_CLASSES:
                    starts.append(child_rect.left)
                # Exclude broad container windows, but reserve concrete controls.
                if cls in _OCCUPIED_CLASSES:
                    occupied.append((child_rect.left, child_rect.right))
            return True

        user.EnumChildWindows(hwnd, _ENUM_CALLBACK(child), 0)
        if not starts:
            from .taskbar_accessibility import cached_controls

            controls = cached_controls(int(hwnd)) or []
            for control in controls:
                if control.get("start"):
                    starts.append(control["left"])
                elif control.get("right", 0) > control.get("left", 0):
                    occupied.append((control["left"], control["right"]))
            if not starts:
                continue

        left, right = bar.left, min(starts) - margin
        for begin, end in occupied:
            if begin < right and end > left:
                left = max(left, end + margin)
        if right - left < 96 * ratio:
            continue
        area = QRect(
            logical.x() + round((left - monitor.left) / ratio),
            logical.y() + round((bar.top - monitor.top) / ratio),
            round((right - left) / ratio),
            round((bar.bottom - bar.top) / ratio),
        )
        if logical.contains(area) and area.height() >= 24:
            return area
    return None
