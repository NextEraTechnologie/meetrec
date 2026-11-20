"""Raccourcis clavier globaux sur macOS (pynput).

Demande l'autorisation « Accessibilité » (Réglages Système → Confidentialité et sécurité). Sans elle, register()
renvoie False et le widget le signale. Les rappels arrivent sur le fil de pynput : ils sont renvoyés au fil Qt.
"""
from __future__ import annotations

import ctypes
from typing import Callable

from PySide6.QtCore import QObject, Signal

from .hotkey_parse import parse_hotkey, to_pynput


def accessibility_granted() -> bool:
    try:
        lib = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
        lib.AXIsProcessTrusted.restype = ctypes.c_bool
        return bool(lib.AXIsProcessTrusted())
    except OSError:
        return False


class HotkeyManager(QObject):
    _fired = Signal(int)

    def __init__(self) -> None:
        super().__init__()
        self._callbacks: dict[int, Callable[[], None]] = {}
        self._combos: dict[str, int] = {}
        self._listener = None
        self._next_id = 1
        self._fired.connect(lambda i: self._callbacks.get(i, lambda: None)())

    def install(self, app) -> None:  # rien à brancher : pynput a son propre fil
        pass

    def register(self, text: str, callback: Callable[[], None]) -> bool:
        parsed = parse_hotkey(text)
        if not parsed or not accessibility_granted():
            return False
        combo = to_pynput(*parsed)
        if combo in self._combos:
            return False
        hk_id = self._next_id
        self._next_id += 1
        self._callbacks[hk_id] = callback
        self._combos[combo] = hk_id
        self._restart()
        return True

    def unregister_all(self) -> None:
        self._callbacks.clear()
        self._combos.clear()
        self._restart()

    def _restart(self) -> None:
        from pynput import keyboard

        if self._listener is not None:
            self._listener.stop()
            self._listener = None
        if self._combos:
            mapping = {combo: (lambda i=i: self._fired.emit(i)) for combo, i in self._combos.items()}
            self._listener = keyboard.GlobalHotKeys(mapping)
            self._listener.daemon = True
            self._listener.start()