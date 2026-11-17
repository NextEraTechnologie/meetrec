"""Captures d'écran pendant la réunion (diapositives, tableaux kanban partagés en visio…).

Une capture est prise toutes les quelques secondes, mais conservée seulement si l'écran a changé.
Les images vont dans <dossier de la réunion>/screens, nommées d'après l'instant de la réunion (en secondes).
Le widget MeetRec est exclu des captures, comme des partages d'écran.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
from PySide6.QtCore import QObject, QTimer, Qt, Signal
from PySide6.QtGui import QCursor, QGuiApplication, QImage

SCREENS_DIR = "screens"
INTERVAL_MS = 10_000
MAX_WIDTH = 1600
MAX_SHOTS = 150
CHANGE_THRESHOLD = 0.02  # écart moyen de luminosité (0-1) à partir duquel l'écran est jugé « changé »


def thumbnail(image: QImage) -> np.ndarray:
    small = image.scaled(64, 36, Qt.AspectRatioMode.IgnoreAspectRatio,
                         Qt.TransformationMode.SmoothTransformation).convertToFormat(QImage.Format.Format_Grayscale8)
    stride = small.bytesPerLine()
    raw = np.frombuffer(small.constBits(), dtype=np.uint8, count=stride * small.height())
    return raw.reshape(small.height(), stride)[:, : small.width()].astype(np.float32) / 255.0


def screen_changed(previous: np.ndarray | None, current: np.ndarray) -> bool:
    return previous is None or float(np.abs(previous - current).mean()) > CHANGE_THRESHOLD


class ScreenWatcher(QObject):
    count_changed = Signal(int)

    def __init__(self, clock, is_recording, parent: QObject | None = None):
        """clock() : instant de la réunion en secondes ; is_recording() : vrai quand l'enregistrement tourne."""
        super().__init__(parent)
        self._clock = clock
        self._is_recording = is_recording
        self.folder: Path | None = None
        self.enabled = False
        self.count = 0
        self._last: np.ndarray | None = None
        self._timer = QTimer(self, interval=INTERVAL_MS)
        self._timer.timeout.connect(self.capture)

    def begin_meeting(self, meeting_folder: Path) -> None:
        self.folder = meeting_folder / SCREENS_DIR
        self.count = 0
        self._last = None
        self.count_changed.emit(0)
        if self.enabled:
            self._timer.start()
            self.capture()

    def end_meeting(self) -> None:
        self._timer.stop()
        self.folder = None

    def set_enabled(self, enabled: bool) -> None:
        self.enabled = enabled
        if enabled and self.folder is not None:
            self._timer.start()
            self.capture(force=True)
        else:
            self._timer.stop()

    def capture(self, force: bool = False) -> bool:
        """Prend une capture de l'écran où se trouve le curseur. Renvoie True si elle a été conservée."""
        if self.folder is None or not self._is_recording() or self.count >= MAX_SHOTS:
            return False
        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        if screen is None:
            return False
        image = screen.grabWindow(0).toImage()
        if image.isNull():
            return False
        small = thumbnail(image)
        if not force and not screen_changed(self._last, small):
            return False
        self._last = small
        if image.width() > MAX_WIDTH:
            image = image.scaledToWidth(MAX_WIDTH, Qt.TransformationMode.SmoothTransformation)
        self.folder.mkdir(parents=True, exist_ok=True)
        if not image.save(str(self.folder / f"{int(self._clock()):06d}.jpg"), "JPG", 75):
            return False
        self.count += 1
        self.count_changed.emit(self.count)
        return True
