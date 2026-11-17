"""Raccourcis clavier globaux via RegisterHotKey (actifs quelle que soit l'application au premier plan)."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
from typing import Callable

from PySide6.QtCore import QAbstractNativeEventFilter

WM_HOTKEY = 0x0312
MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x8, 0x4000

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
_user32.RegisterHotKey.restype = wintypes.BOOL
_user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]

_MODS = {"CTRL": MOD_CONTROL, "CONTROL": MOD_CONTROL, "ALT": MOD_ALT, "SHIFT": MOD_SHIFT, "MAJ": MOD_SHIFT, "WIN": MOD_WIN}
_KEYS = {"SPACE": 0x20, "ESPACE": 0x20, "PAUSE": 0x13, "INSERT": 0x2D, "HOME": 0x24, "END": 0x23}


def parse_hotkey(text: str) -> tuple[int, int] | None:
    """« Ctrl+Alt+R » → (modificateurs, code de touche virtuelle). None si invalide."""
    mods, vk = 0, 0
    for part in (p.strip().upper() for p in text.split("+") if p.strip()):
        if part in _MODS:
            mods |= _MODS[part]
        elif len(part) == 1 and (part.isalpha() or part.isdigit()):
            vk = ord(part)
        elif part.startswith("F") and part[1:].isdigit() and 1 <= int(part[1:]) <= 24:
            vk = 0x70 + int(part[1:]) - 1
        elif part in _KEYS:
            vk = _KEYS[part]
        else:
            return None
    if not vk or not mods:
        return None
    return mods, vk


class HotkeyManager(QAbstractNativeEventFilter):
    def __init__(self) -> None:
        super().__init__()
        self._callbacks: dict[int, Callable[[], None]] = {}
        self._next_id = 1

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
