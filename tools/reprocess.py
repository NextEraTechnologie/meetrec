"""Retraite une réunion de l'historique avec les réglages actuels (comme « Retranscrire » dans l'application).

Usage : uv run python tools/reprocess.py <id de la réunion>
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from meetrec.config import Settings  # noqa: E402
from meetrec.pipeline.job import process_meeting  # noqa: E402
from meetrec.store.db import Store  # noqa: E402

settings = Settings.load()
store = Store(Path(settings.data_dir) / "meetrec.db")
meeting_id = int(sys.argv[1])
meeting = store.get_meeting(meeting_id)
if meeting is None:
    sys.exit(f"Réunion {meeting_id} introuvable")
t0 = time.time()
last = [""]


def report(msg: str) -> None:
    head = msg.split(":")[0]
    if head != last[0]:
        last[0] = head
        print(f"  [{time.time() - t0:6.1f} s] {msg}", flush=True)


warning = process_meeting(meeting_id, settings, store, report)
meeting = store.get_meeting(meeting_id)
print(f"Statut : {meeting['status']} ; moteur : {meeting['engine']} ; {time.time() - t0:.0f} s")
if warning:
    print("Avertissement :", warning)
print("\n" + (Path(meeting["folder"]) / "compte-rendu.md").read_text(encoding="utf-8"))
