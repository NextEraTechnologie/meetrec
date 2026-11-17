"""Diagnostic : compare des modèles d'empreinte vocale pour choisir le modèle et le seuil de fusion.

Deux mesures par modèle :
- même personne dans trois langues (extraits d'une réunion enregistrée) → similarités à garder HAUTES ;
- quatre personnes différentes (enregistrement d'essai public du projet sherpa-onnx) → similarités BASSES.

Usage : uv run python tools/probe_voices.py <dossier de réunion> "5.2-9.8:fr,10.5-16.1:ar,17.5-21.1:en"
"""
import sys
import tempfile
import time
import wave
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from meetrec.audio import RATE  # noqa: E402
from meetrec.audio.encode import load_tracks  # noqa: E402
from meetrec.pipeline import diarize as dz  # noqa: E402

MODELS = [
    "3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx",
    "wespeaker_en_voxceleb_resnet34_LM.onnx",
    "3dspeaker_speech_campplus_sv_zh_en_16k-common_advanced.onnx",
    "nemo_en_titanet_small.onnx",
]
FOUR_URL = "https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-segmentation-models/0-four-speakers-zh.wav"

mic = load_tracks(Path(sys.argv[1]))[0]
own = {}
for part in sys.argv[2].split(","):
    times, _, label = part.partition(":")
    a, b = (float(x) for x in times.split("-"))
    own[label] = mic[int(a * RATE) : int(b * RATE)]

four_path = Path(tempfile.gettempdir()) / "meetrec_four_speakers.wav"
if not four_path.exists():
    dz._download(FOUR_URL, four_path)
with wave.open(str(four_path), "rb") as w:
    assert w.getframerate() == RATE and w.getnchannels() == 1
    four = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float32) / 32768
print(f"Essai public : {len(four) / RATE:.0f} s, 4 personnes")

for model in MODELS:
    print(f"\n=== {model}")
    try:
        embedder = dz.VoiceEmbedder(model)
    except Exception as exc:
        print("  indisponible :", str(exc)[:120])
        continue
    embs = {k: embedder.embed(v) for k, v in own.items()}
    keys = list(embs)
    same = [dz.similarity(embs[a], embs[b]) for i, a in enumerate(keys) for b in keys[i + 1 :]]
    print("  même personne, langues différentes :", " ".join(f"{s:.2f}" for s in same), f"→ min {min(same):.2f}")

    t0 = time.time()
    turns = dz.diarize(four, threshold=0.5, embedding_file=model)
    raw = sorted({t.speaker for t in turns})
    voices = {s: embedder.embed(dz.speech_of(four, turns, s)) for s in raw}
    voices = {k: v for k, v in voices.items() if v is not None}
    seconds = {s: sum(t.end - t.start for t in turns if t.speaker == s) for s in raw}
    ks = sorted(voices)
    cross = [(dz.similarity(voices[a], voices[b]), a, b) for i, a in enumerate(ks) for b in ks[i + 1 :]]
    print(f"  4 personnes : {len(raw)} groupes bruts en {time.time() - t0:.0f} s ; temps "
          + " ".join(f"{s}:{seconds[s]:.0f}s" for s in raw))
    print("  similarités entre groupes :", " ".join(f"{a}-{b}:{s:.2f}" for s, a, b in sorted(cross, reverse=True)))
    # Personne de la réunion contre les quatre autres : doit rester bas
    whole = embedder.embed(np.concatenate(list(own.values())))
    other = [dz.similarity(whole, v) for v in voices.values()]
    print("  utilisateur contre ces groupes : max", f"{max(other):.2f}")
    for thr in (0.3, 0.4, 0.5, 0.6):
        mapping = dz.merge_voices(voices, seconds, thr)
        big = {v for k, v in mapping.items() if seconds[k] >= 2.0}
        print(f"    seuil de fusion {thr:.1f} → {len(set(mapping.values()))} locuteurs ({len(big)} parlant plus de 2 s)")
