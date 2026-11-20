"""Exclut les fenêtres de l'application des partages et captures d'écran.

- Windows : SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE), depuis Windows 10 version 2004.
- macOS : NSWindow.sharingType = none. Depuis macOS 15, ScreenCaptureKit (utilisé par Zoom, Teams, Meet…) peut
  ignorer ce réglage : c'est pourquoi MeetRec se masque aussi entièrement pendant un partage (share_detect).

Qt peut recréer la fenêtre native (changement de drapeaux, popups, menus) : le filtre réapplique donc
l'exclusion à chaque affichage de toute fenêtre de premier niveau.
"""
from __future__ import annotations

import sys

from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import QWidget

if sys.platform == "win32":
    from .capture_win import is_excluded, round_corners, set_excluded
elif sys.platform == "darwin":
    from .capture_mac import is_excluded, round_corners, set_excluded
else:
    from .capture_stub import is_excluded, round_corners, set_excluded

__all__ = ["CaptureExclusionFilter", "is_excluded", "round_corners", "set_excluded"]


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