"""Liste les fenêtres visibles de MeetRec qui ne sont PAS exclues des partages d'écran.

Affiche widget, infobulle, menu, réglages, historique et boîte de dialogue, puis énumère toutes les
fenêtres Windows du processus (y compris celles que Qt crée lui-même : ombres, popups).
Usage : uv run python tools/probe_capture.py
"""
import ctypes
import os
import sys
import tempfile
from ctypes import wintypes
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import QPoint, QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication, QMenu, QMessageBox, QToolTip  # noqa: E402

from meetrec.app import Controller  # noqa: E402
from meetrec.config import Settings  # noqa: E402
from meetrec.platform.capture_exclusion import CaptureExclusionFilter  # noqa: E402
from meetrec.ui.history import HistoryWindow  # noqa: E402
from meetrec.ui.settings import SettingsDialog  # noqa: E402
from meetrec.ui.widget import FloatingWidget  # noqa: E402

user32 = ctypes.WinDLL("user32", use_last_error=True)
WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


def own_windows() -> list[dict]:
    found = []

    @WNDENUMPROC
    def visit(hwnd, _):
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value == os.getpid():
            cls, title = ctypes.create_unicode_buffer(256), ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, cls, 256)
            user32.GetWindowTextW(hwnd, title, 256)
            rect, affinity = wintypes.RECT(), wintypes.DWORD()
            user32.GetWindowRect(hwnd, ctypes.byref(rect))
            user32.GetWindowDisplayAffinity(hwnd, ctypes.byref(affinity))
            ex = user32.GetWindowLongW(hwnd, -20) & 0xFFFFFFFF
            found.append(dict(cls=cls.value, title=title.value, visible=bool(user32.IsWindowVisible(hwnd)),
                              size=(rect.right - rect.left, rect.bottom - rect.top), affinity=affinity.value, ex=hex(ex)))
        return True

    user32.EnumWindows(visit, 0)
    return found


app = QApplication(sys.argv)
settings = replace(Settings.load(), data_dir=tempfile.mkdtemp(prefix="meetrec_probe_"))
settings.save = lambda: None
exclusion = CaptureExclusionFilter(True)
app.installEventFilter(exclusion)
controller = Controller(settings)
widget = FloatingWidget(controller)
widget.place(-1, -1)
widget.show()
keep = []


def open_everything():
    QToolTip.showText(widget.mapToGlobal(QPoint(10, 40)), "Infobulle de test", widget)
    menu = QMenu()
    menu.addAction("Action")
    menu.popup(widget.mapToGlobal(QPoint(0, 60)))
    dialog, history = SettingsDialog(settings), HistoryWindow(controller)
    dialog.show()
    history.show()
    box = QMessageBox(QMessageBox.Icon.Information, "MeetRec", "Boîte de dialogue")
    box.show()
    keep.extend([menu, dialog, history, box])
    QTimer.singleShot(800, report)


def report():
    app.processEvents()
    bad = 0
    for w in own_windows():
        if w["visible"] and w["affinity"] != 0x11:
            bad += 1
            print("NON EXCLUE :", w)
    total = sum(w["visible"] for w in own_windows())
    print(f"{total} fenêtres visibles, {bad} non exclue(s)")
    app.quit()


QTimer.singleShot(500, open_everything)
QTimer.singleShot(15000, app.quit)
app.exec()
