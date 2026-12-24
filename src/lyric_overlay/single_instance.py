"""Keep one Lyricfy per data folder; a second launch shows the running one."""
from __future__ import annotations

import hashlib
import os
import sys
import threading

from PySide6.QtCore import QObject, Signal

from .config import APP_DATA_DIR

_ERROR_ALREADY_EXISTS = 183
_WAIT_OBJECT_0 = 0
_INFINITE = 0xFFFFFFFF
_ASFW_ANY = 0xFFFFFFFF


def _event_name() -> str:
    # Development and installed builds use different data folders, so both can run.
    folder = os.path.normcase(os.path.abspath(APP_DATA_DIR))
    return f"Local\\Lyricfy-{hashlib.sha256(folder.encode('utf-8')).hexdigest()[:16]}"


class SingleInstance(QObject):
    activated = Signal()

    def __init__(self, name: str | None = None, parent=None):
        super().__init__(parent)
        self.already_running = False
        self._handle = None
        if sys.platform != "win32":
            return

        import ctypes
        from ctypes import wintypes

        self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._kernel32.CreateEventW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
        self._kernel32.CreateEventW.restype = wintypes.HANDLE
        self._kernel32.SetEvent.argtypes = [wintypes.HANDLE]
        self._kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        self._kernel32.WaitForSingleObject.restype = wintypes.DWORD
        # Auto-reset, so a launch during startup is still seen once listening starts.
        self._handle = self._kernel32.CreateEventW(None, False, False, name or _event_name())
        self.already_running = bool(self._handle) and ctypes.get_last_error() == _ERROR_ALREADY_EXISTS

    def notify_running(self) -> None:
        import ctypes
        from ctypes import wintypes

        allow_foreground = ctypes.windll.user32.AllowSetForegroundWindow
        allow_foreground.argtypes = [wintypes.DWORD]
        allow_foreground(_ASFW_ANY)
        self._kernel32.SetEvent(self._handle)

    def listen(self) -> None:
        if self._handle:
            threading.Thread(target=self._wait_for_launches, daemon=True).start()

    def _wait_for_launches(self) -> None:
        while self._kernel32.WaitForSingleObject(self._handle, _INFINITE) == _WAIT_OBJECT_0:
            self.activated.emit()
