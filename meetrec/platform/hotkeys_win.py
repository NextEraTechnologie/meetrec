"""Raccourcis clavier globaux via RegisterHotKey (Windows) : actifs quelle que soit l'application au premier plan."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
from typing import Callable

from PySide6.QtCore import QAbstractNativeEventFilter

from .hotkey_parse import MOD_NOREPEAT, parse_hotkey

WM_HOTKEY = 0x0312

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
_user32.RegisterHotKey.restype = wintypes.BOOL
_user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]


class HotkeyManager(QAbstractNativeEventFilter):
    def __init__(self) -> None:
        super().__init__()
        self._callbacks: dict[int, Callable[[], None]] = {}
        self._next_id = 1

    def install(self, app) -> None:
        app.installNativeEventFilter(self)

    def register(self, text: str, callback: Callable[[], None]) -> bool:
        """Enregistre un raccourci. False s'il est invalide ou déjà pris par une autre application."""
        parsed = parse_hotkey(text)
        if not parsed:
            return False
        mods, vk = parsed
        hk_id = self._next_id
        if not _user32.RegisterHotKey(None, hk_id, mods | MOD_NOREPEAT, vk):
            return False
        self._next_id += 1
        self._callbacks[hk_id] = callback
        return True

    def unregister_all(self) -> None:
        for hk_id in self._callbacks:
            _user32.UnregisterHotKey(None, hk_id)
        self._callbacks.clear()

    def nativeEventFilter(self, event_type, message):  # noqa: N802
        if event_type == b"windows_generic_MSG":
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == WM_HOTKEY:
                cb = self._callbacks.get(int(msg.wParam))
                if cb:
                    cb()
                    return True, 0
        return False, 0