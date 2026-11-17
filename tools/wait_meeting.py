"""Attend la fin du traitement d'une réunion par l'application, puis affiche le résultat.

Ne lance aucun traitement lui-même : il lit seulement la base. Usage :
    uv run python tools/wait_meeting.py <id> [minutes max]
"""
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from meetrec.config import VOICES_DB, Settings  # noqa: E402
from meetrec.export.document import speaking_time_lines, transcript_rows  # noqa: E402
from meetrec.store.db import Store  # noqa: E402
from meetrec.store.voices import VoiceStore  # noqa: E402

meeting_id = int(sys.argv[1])
limit = float(sys.argv[2]) * 60 if len(sys.argv) > 2 else 3600
settings = Settings.load()
store = Store(Path(settings.data_dir) / "meetrec.db")
t0 = time.time()
peak = 0
while time.time() - t0 < limit:
    m = store.get_meeting(meeting_id)
    if m is None or m["status"] in ("done", "error"):
        break
    try:
        used = int(subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                                  capture_output=True, text=True, timeout=10).stdout.split()[0])
        peak = max(peak, used)
    except Exception:
        pass
    time.sleep(5)

m = store.get_meeting(meeting_id)
print(f"Statut : {m['status']} après {time.time() - t0:.0f} s d'attente ; durée de la réunion {m['duration']:.0f} s")
print(f"Moteur : {m['engine']} ; pic de mémoire GPU utilisée (toutes applications) : {peak} Mo")
print(f"Avertissement : {m['error'] or 'aucun'}")
segments = store.list_segments(meeting_id)
langs = {}
for s in segments:
    langs[s["lang"]] = langs.get(s["lang"], 0) + 1
print(f"Segments : {len(segments)} ({langs}) ; traduits : {sum(1 for s in segments if s['text_fr'])}")
voices = VoiceStore(VOICES_DB).meeting(m["folder"])
for key, name in store.speakers(meeting_id).items():
    print(f"  {key:7} → {name:20} {'empreinte' if key in voices else 'pas d empreinte'}")
print("\n".join(speaking_time_lines(transcript_rows(store, meeting_id)) or ["(un seul locuteur)"]))
print(f"Compte rendu : {len(m['summary_md'])} caractères")
print(m["summary_md"][:1500])
print("Fichiers :", sorted(p.name for p in Path(m["folder"]).iterdir()))
