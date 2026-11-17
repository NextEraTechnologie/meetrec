"""Test manuel : enregistre quelques secondes (micro + son du PC), compresse et relit.

Usage : uv run python tools/smoke_record.py [secondes]
"""
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from meetrec.audio import RATE  # noqa: E402
from meetrec.audio.encode import encode_folder, load_tracks  # noqa: E402
from meetrec.audio.recorder import Recorder, list_microphones  # noqa: E402

seconds = float(sys.argv[1]) if len(sys.argv) > 1 else 4.0
folder = Path(tempfile.mkdtemp(prefix="meetrec_smoke_"))
print("Micros :", list_microphones())
rec = Recorder()
rec.start(folder)
print("Sources :", rec.sources)
peaks = [0.0, 0.0]
t0 = time.time()
while time.time() - t0 < seconds:
    time.sleep(0.1)
    mic, system = rec.levels()
    peaks = [max(peaks[0], mic), max(peaks[1], system)]
rec.pause()
time.sleep(1.0)
rec.resume()
time.sleep(1.0)
duration = rec.stop()
sizes = {p.name: p.stat().st_size for p in folder.iterdir()}
print(f"Durée active : {duration:.2f} s (attendu ≈ {seconds + 1:.1f}) ; crêtes micro/PC : {peaks[0]:.3f} / {peaks[1]:.3f}")
print("Fichiers PCM :", sizes, "→ attendu", int(duration * RATE) * 2, "octets chacun")
out = encode_folder(folder)
mic_a, sys_a = load_tracks(folder)
print(f"{out.name} : {out.stat().st_size} octets ; relu : micro {len(mic_a) / RATE:.2f} s, PC {len(sys_a) / RATE:.2f} s")
print(f"RMS micro {np.sqrt(np.mean(mic_a ** 2)):.5f} ; RMS PC {np.sqrt(np.mean(sys_a ** 2)):.5f}")
print("Dossier :", folder)
