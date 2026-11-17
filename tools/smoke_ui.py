"""Test manuel de l'interface : affiche le widget ~4 s, vérifie l'exclusion de capture,
les raccourcis, un cycle enregistrer/marqueur/pause/arrêt, les réglages et l'historique.
N'utilise ni le dossier de réunions réel ni le traitement après réunion.

Usage : uv run python tools/smoke_ui.py
"""
import sys
import tempfile
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from meetrec.app import Controller  # noqa: E402
from meetrec.config import Settings  # noqa: E402
from meetrec.platform.capture_exclusion import CaptureExclusionFilter, is_excluded  # noqa: E402
from meetrec.platform.hotkeys import HotkeyManager  # noqa: E402
from meetrec.ui.history import HistoryWindow  # noqa: E402
from meetrec.ui.settings import SettingsDialog  # noqa: E402
from meetrec.ui.widget import FloatingWidget  # noqa: E402

app = QApplication(sys.argv)
app.setQuitOnLastWindowClosed(False)
settings = replace(Settings.load(), data_dir=tempfile.mkdtemp(prefix="meetrec_ui_"), widget_x=-1, widget_y=-1)
settings.save = lambda: None  # ne touche pas aux vrais réglages
exclusion = CaptureExclusionFilter(True)
app.installEventFilter(exclusion)
controller = Controller(settings)
processed = []
controller.process = lambda mid, summary_only=False: processed.append(mid)
widget = FloatingWidget(controller)
widget.place(-1, -1)
widget.show()
hotkeys = HotkeyManager()
app.installNativeEventFilter(hotkeys)
results = {}
messages = []
controller.message.connect(messages.append)


def step1():
    results["widget exclu de la capture"] = is_excluded(widget)
    results["raccourcis enregistrés"] = all(
        hotkeys.register(k, lambda: None)
        for k in (settings.hotkey_toggle, settings.hotkey_pause, settings.hotkey_marker, settings.hotkey_hide)
    )
    controller.toggle()
    results["enregistrement démarré"] = controller.state == "recording"
    QTimer.singleShot(1500, step2)


def step2():
    results["chrono actif"] = widget.timer_lbl.text() != "00:00:00" or controller.recorder.elapsed() > 1.0
    widget.marker_btn.click()
    widget.note_edit.setText("Note de test")
    widget._save_note()
    controller.pause_toggle()
    results["pause"] = controller.state == "paused" and widget.pause_btn.text() == "▶"
    controller.pause_toggle()
    QTimer.singleShot(700, step3)


def step3():
    mid = controller.meeting_id
    controller.toggle()
    m = controller.store.get_meeting(mid)
    markers = controller.store.list_markers(mid)
    results["arrêt et durée"] = controller.state == "idle" and m["status"] == "recorded" and 1.5 < m["duration"] < 4
    results["marqueur + note"] = len(markers) == 1 and markers[0]["text"] == "Note de test"
    results["traitement demandé"] = processed == [mid]

    dialog = SettingsDialog(settings)
    dialog.show()
    history = HistoryWindow(controller)
    history.show()
    app.processEvents()
    results["réglages exclus de la capture"] = is_excluded(dialog)
    results["historique exclu de la capture"] = is_excluded(history)
    results["historique liste la réunion"] = history.list.count() == 1 and history.title.text() == m["title"]
    exclusion.set_enabled(False)
    results["exclusion désactivable"] = not is_excluded(widget)
    dialog.close()
    history.close()
    hotkeys.unregister_all()
    QTimer.singleShot(200, app.quit)


QTimer.singleShot(500, step1)
QTimer.singleShot(15000, app.quit)  # garde-fou
app.exec()
print("Messages :", messages)
for name, ok in results.items():
    print(("OK   " if ok else "ÉCHEC"), name)
sys.exit(0 if results and all(results.values()) and len(results) == 12 else 1)
