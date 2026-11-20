"""Fenêtres visibles de toutes les applications : (classe ou application, titre).

Sert à repérer un partage d'écran (share_detect) et la fenêtre de visio ouverte (context).
Sur macOS, le titre des fenêtres d'autres applications n'est lisible qu'avec l'autorisation
« Enregistrement de l'écran » ; sans elle, seul le nom de l'application l'est.
"""
from __future__ import annotations

import sys


def visible_windows() -> list[tuple[str, str]]:
    if sys.platform == "win32":
        return _windows()
    if sys.platform == "darwin":
        return _macos()
    return []


def _windows() -> list[tuple[str, str]]:
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    found: list[tuple[str, str]] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(hwnd, _lparam):
        if user32.IsWindowVisible(hwnd):
            cls, title = ctypes.create_unicode_buffer(128), ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, cls, 128)
            user32.GetWindowTextW(hwnd, title, 256)
            found.append((cls.value, title.value))
        return True

    user32.EnumWindows(visit, 0)
    return found


def _macos() -> list[tuple[str, str]]:
    from Quartz import CGWindowListCopyWindowInfo, kCGNullWindowID, kCGWindowListOptionOnScreenOnly

    found = []
    for info in CGWindowListCopyWindowInfo(kCGWindowListOptionOnScreenOnly, kCGNullWindowID) or []:
        found.append((str(info.get("kCGWindowOwnerName", "") or ""), str(info.get("kCGWindowName", "") or "")))
    return found


def window_titles() -> list[str]:
    """Titres des fenêtres visibles. Sur macOS, « application — titre » pour que Zoom, Teams… restent reconnaissables."""
    if sys.platform == "darwin":
        return [f"{owner} - {title}" if title else owner for owner, title in visible_windows() if owner or title]
    return [title for _cls, title in visible_windows() if title]