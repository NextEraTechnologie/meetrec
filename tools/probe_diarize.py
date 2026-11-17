"""Diagnostic : séparation des voix d'une réunion, sans rien écrire dans la base (processeur seul).

Les tours de parole bruts sont gardés dans un fichier temporaire pour relancer vite.
Usage : uv run python tools/probe_diarize.py <dossier de réunion>
"""
import pickle
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from meetrec.audio import RATE  # noqa: E402
from meetrec.audio.encode import load_tracks  # noqa: E402
from meetrec.config import Settings  # noqa: E402
from meetrec.pipeline import diarize as dz  # noqa: E402

folder = Path(sys.argv[1])
settings = Settings.load()
mic, system = load_tracks(folder)
for label, track in (("micro", mic), ("son du PC", system)):
    rms = float(np.sqrt(np.mean(track.astype(np.float64) ** 2))) if len(track) else 0.0
    print(f"{label} : {len(track) / RATE:.0f} s, niveau moyen {20 * np.log10(rms + 1e-9):.0f} dB")

cache = Path(tempfile.gettempdir()) / f"meetrec_turns_{folder.name}.pkl"
t0 = time.time()
if cache.exists():
    turns = pickle.loads(cache.read_bytes())
else:
    turns = dz.diarize(mic, threshold=settings.voice_cluster_threshold)
    cache.write_bytes(pickle.dumps(turns))
raw = sorted({t.speaker for t in turns})
seconds = {s: sum(t.end - t.start for t in turns if t.speaker == s) for s in raw}
print(f"{len(turns)} tours, {len(raw)} groupes bruts en {time.time() - t0:.0f} s")

embedder = dz.VoiceEmbedder()
t0 = time.time()
merged, voices = dz.refine(mic, turns, embedder, settings.voice_merge_threshold)
total = {s: sum(t.end - t.start for t in merged if t.speaker == s) for s in {t.speaker for t in merged}}
order = sorted(total, key=lambda s: -total[s])
print(f"Après regroupement ({time.time() - t0:.0f} s) : {len(order)} locuteurs")
for s in order:
    print(f"  locuteur {s:4d} : {total[s]:6.0f} s {'' if s in voices else '(sans empreinte)'}")
keys = [s for s in order if s in voices]
print("Ressemblance entre locuteurs :")
for a in keys:
    print(f"  {a:4d} " + " ".join(f"{dz.similarity(voices[a], voices[b]):5.2f}" for b in keys))
print("Alternance des 40 premiers tours :", " ".join(str(order.index(t.speaker) + 1) for t in merged[:40]))
