"""Exclut les fenêtres de l'application des partages et captures d'écran.

Utilise SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE), disponible depuis
Windows 10 version 2004. Qt peut recréer la fenêtre native (changement de
drapeaux, popups, menus) : le filtre réapplique donc l'exclusion à chaque
affichage de toute fenêtre de premier niveau.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes

from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import QWidget

WDA_NONE = 0x0
WDA_EXCLUDEFROMCAPTURE = 0x11
DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWCP_ROUND = 2

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
_user32.SetWindowDisplayAffinity.restype = wintypes.BOOL
_user32.GetWindowDisplayAffinity.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
_user32.GetWindowDisplayAffinity.restype = wintypes.BOOL
_dwmapi = ctypes.WinDLL("dwmapi")


def set_excluded(widget: QWidget, excluded: bool) -> bool:
    hwnd = int(widget.winId())
    return bool(_user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE if excluded else WDA_NONE))


def is_excluded(widget: QWidget) -> bool:
    value = wintypes.DWORD(0)
    if not _user32.GetWindowDisplayAffinity(int(widget.winId()), ctypes.byref(value)):
        return False
    return value.value == WDA_EXCLUDEFROMCAPTURE


def round_corners(widget: QWidget) -> None:
    """Coins arrondis natifs de Windows 11 pour une fenêtre sans bordure."""
    pref = ctypes.c_int(DWMWCP_ROUND)
    _dwmapi.DwmSetWindowAttribute(
        wintypes.HWND(int(widget.winId())), DWMWA_WINDOW_CORNER_PREFERENCE, ctypes.byref(pref), ctypes.sizeof(pref)
    )


class CaptureExclusionFilter(QObject):
    """Filtre d'événements global : applique l'exclusion à toutes les fenêtres."""

    def __init__(self, enabled: bool = True, parent: QObject | None = None):
        super().__init__(parent)
        self.enabled = enabled

    def set_enabled(self, enabled: bool) -> None:
        from PySide6.QtWidgets import QApplication

        self.enabled = enabled
        for w in QApplication.topLevelWidgets():
            if w.isVisible():
                set_excluded(w, enabled)

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:  # noqa: N802
        if event.type() in (QEvent.Type.Show, QEvent.Type.WinIdChange):
            if isinstance(obj, QWidget) and obj.isWindow():
                set_excluded(obj, self.enabled)
        return False
