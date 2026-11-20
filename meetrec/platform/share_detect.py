"""Détecte un partage d'écran en cours (Zoom, Teams, Meet, Webex…) pour que MeetRec s'efface le temps du partage.

L'exclusion de capture de Windows cache nos fenêtres aux logiciels qui la respectent, mais certains modes de
partage (partage d'une fenêtre, capture avancée de Zoom) signalent quand même une fenêtre posée par-dessus
le contenu partagé : zone grisée ou hachurée. La seule garantie est de ne rien afficher pendant le partage.

La détection repose sur les fenêtres de contrôle que ces logiciels ouvrent quand on partage (barre
« Vous partagez votre écran », « Arrêter le partage »…). Elle est volontairement large : un faux positif
masque le widget un moment (l'enregistrement continue), un oubli laisserait le widget visible.
"""
from __future__ import annotations

from PySide6.QtCore import QObject, QTimer, Signal

# Classes de fenêtre propres à ces logiciels, ouvertes seulement pendant un partage
SHARE_CLASSES = ("ZPFloatToolbarClass", "ZPShareBorderWndClass")

# Fragments (minuscules) du titre des barres de partage
SHARE_TITLES = (
    "you are screen sharing", "you're screen sharing", "you are sharing", "you're sharing",
    "vous partagez", "partage d'écran en cours", "is sharing your screen", "partage votre écran",
    "sharing control bar", "barre de contrôle du partage", "barre de contrôle de partage",
    "stop sharing", "arrêter le partage", "stop presenting", "arrêter la présentation",
    "stop share", "arrêter le partage d'écran",
)


def sharing_in(windows: list[tuple[str, str]]) -> bool:
    """windows : (classe, titre) des fenêtres visibles."""
    for cls, title in windows:
        if cls in SHARE_CLASSES:
            return True
        low = title.casefold()
        if low and any(fragment in low for fragment in SHARE_TITLES):
            return True
    return False


def visible_windows() -> list[tuple[str, str]]:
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


class ShareWatcher(QObject):
    sharing_changed = Signal(bool)

    def __init__(self, interval_ms: int = 1500, parent: QObject | None = None):
        super().__init__(parent)
        self.sharing = False
        self._timer = QTimer(self, interval=interval_ms)
        self._timer.timeout.connect(self.check)

    def start(self) -> None:
        self._timer.start()

    def stop(self) -> None:
        self._timer.stop()

    def check(self) -> None:
        try:
            now = sharing_in(visible_windows())
        except Exception:  # noqa: BLE001 — la détection ne doit jamais gêner l'application
            return
        if now != self.sharing:
            self.sharing = now
            self.sharing_changed.emit(now)
