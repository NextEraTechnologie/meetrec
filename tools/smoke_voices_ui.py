"""Test de l'interface des voix, sans fenêtre visible, sans GPU et sans toucher aux données réelles.

Usage : uv run python tools/smoke_voices_ui.py
"""
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import meetrec.app as app_module  # noqa: E402
from meetrec.config import Settings  # noqa: E402

work = Path(tempfile.mkdtemp(prefix="meetrec_voices_ui_"))
app_module.VOICES_DB = work / "voices.db"
app = QApplication(sys.argv)
settings = Settings(data_dir=str(work / "reunions"))
settings.save = lambda: None
controller = app_module.Controller(settings)

from meetrec.ui.history import HistoryWindow, VoicesDialog  # noqa: E402


def unit(*v):
    a = np.array(v + (0.0,) * (8 - len(v)), dtype=np.float32)
    return a / np.linalg.norm(a)


folder = work / "reunions" / "r1"
folder.mkdir(parents=True)
mid = controller.store.create_meeting("Point projet", "2026-11-16T10:00:00", str(folder))
controller.store.update_meeting(mid, duration=120.0, status="done")
controller.store.replace_transcript(
    mid,
    [dict(start=0, end=40, speaker="mic:0", text="Bonjour à tous"),
     dict(start=41, end=100, speaker="sys:0", text="Bonjour, voici le devis"),
     dict(start=101, end=120, speaker="sys:1", text="Merci")],
    {"mic:0": "Moi", "sys:0": "Interlocuteur 1", "sys:1": "Interlocuteur 2"},
)
controller.voices.save_meeting(str(folder), "m1", {"mic:0": unit(1), "sys:0": unit(0, 1), "sys:1": unit(0, 0, 1)}, {})

results = {}
history = HistoryWindow(controller)
history.show()
app.processEvents()
table = history.speakers
results["3 locuteurs listés avec 4 colonnes"] = table.rowCount() == 3 and table.columnCount() == 4
results["temps de parole affiché"] = table.item(1, 2).text() == "00:59 (50%)"
results["voix inconnue signalée"] = table.item(1, 3).text().startswith("inconnue")
results["temps de parole dans le compte rendu"] = "Temps de parole" in history.summary_view.toPlainText()

table.item(1, 1).setText("Karim")  # l'utilisateur renomme « Interlocuteur 1 »
app.processEvents()
profiles = controller.voices.profiles()
results["voix mémorisée au renommage"] = [(p.name, p.samples) for p in profiles] == [("Karim", 1)]
results["statut passé à « mémorisée »"] = history.speakers.item(1, 3).text() == "mémorisée"
results["nom dans la transcription"] = "Karim" in history.transcript_view.toPlainText()
results["export mis à jour"] = "**Karim**" in (folder / "compte-rendu.md").read_text(encoding="utf-8")

dialog = VoicesDialog(controller, history)
results["dialogue : 1 voix listée"] = dialog.table.rowCount() == 1 and dialog.table.item(0, 0).text() == "Karim"
controller.voices.delete_profile(profiles[0].id)
dialog._fill()
results["dialogue : suppression"] = dialog.table.rowCount() == 0

for name, ok in results.items():
    print(("OK   " if ok else "ÉCHEC"), name)
sys.exit(0 if all(results.values()) else 1)
