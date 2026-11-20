"""Exclusion de capture sous macOS : NSWindow.sharingType, et fenêtre visible par-dessus les applications plein écran.

Nécessite pyobjc-framework-Cocoa. Qt donne comme identifiant de fenêtre le pointeur de la NSView : on en déduit la
NSWindow. NSWindowSharingNone cache la fenêtre aux captures « classiques » ; ScreenCaptureKit (macOS 15+) peut l'ignorer.
"""
from __future__ import annotations

import ctypes

NS_WINDOW_SHARING_NONE = 0
NS_WINDOW_SHARING_READ_ONLY = 1
# NSWindowCollectionBehavior : visible sur tous les bureaux et par-dessus une application en plein écran
CAN_JOIN_ALL_SPACES = 1 << 0
FULL_SCREEN_AUXILIARY = 1 << 8
STATUS_WINDOW_LEVEL = 25


def _window(widget):
    import objc

    view = objc.objc_object(c_void_p=ctypes.c_void_p(int(widget.winId())))
    return view.window()


def set_excluded(widget, excluded: bool) -> bool:
    try:
        window = _window(widget)
        if window is None:
            return False
        window.setSharingType_(NS_WINDOW_SHARING_NONE if excluded else NS_WINDOW_SHARING_READ_ONLY)
        return True
    except Exception:  # noqa: BLE001 — jamais bloquant : la fenêtre reste affichée
        return False


def is_excluded(widget) -> bool:
    try:
        window = _window(widget)
        return window is not None and int(window.sharingType()) == NS_WINDOW_SHARING_NONE
    except Exception:  # noqa: BLE001
        return False


def round_corners(widget) -> None:
    """Sur macOS : place le widget par-dessus les autres fenêtres, y compris celles en plein écran."""
    try:
        window = _window(widget)
        if window is not None:
            window.setCollectionBehavior_(CAN_JOIN_ALL_SPACES | FULL_SCREEN_AUXILIARY)
            window.setLevel_(STATUS_WINDOW_LEVEL)
    except Exception:  # noqa: BLE001
        pass