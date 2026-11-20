"""Raccourcis clavier globaux : Windows (RegisterHotKey), macOS (pynput). Les tests et le serveur n'en ont pas."""
from __future__ import annotations

import sys

from .hotkey_parse import MOD_ALT, MOD_CONTROL, MOD_NOREPEAT, MOD_SHIFT, MOD_WIN, parse_hotkey, to_pynput

if sys.platform == "win32":
    from .hotkeys_win import HotkeyManager
elif sys.platform == "darwin":
    from .hotkeys_mac import HotkeyManager
else:
    from .hotkeys_stub import HotkeyManager

__all__ = ["HotkeyManager", "MOD_ALT", "MOD_CONTROL", "MOD_NOREPEAT", "MOD_SHIFT", "MOD_WIN", "parse_hotkey", "to_pynput"]