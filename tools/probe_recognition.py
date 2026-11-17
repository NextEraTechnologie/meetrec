"""Test de bout en bout de la reconnaissance des voix, sur de vraies voix et sans toucher aux données réelles.

Réunion A : micro = extraits de la voix de l'utilisateur ; son du PC = 1re moitié d'un enregistrement
            public à quatre personnes. On nomme tous les locuteurs (comme dans l'historique).
Réunion B : micro = d'autres extraits de l'utilisateur ; son du PC = 2de moitié de l'enregistrement.
            On vérifie qui est reconnu tout seul.

Usage : uv run python tools/probe_recognition.py <dossier de réunion> "<extraits A>" "<extraits B>"
  extraits : "5.2-9.8,10.5-12.8" (secondes de la piste micro)
"""
import sys
import tempfile
import wave
from dataclasses import replace
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from meetrec.audio import MIC_PCM, RATE, SYS_PCM  # noqa: E402
from meetrec.audio.encode import load_tracks  # noqa: E402
from meetrec.config import Settings  # noqa: E402
from meetrec.export.document import speaking_time_lines, transcript_rows  # noqa: E402
from meetrec.pipeline import diarize as dz  # noqa: E402
from meetrec.pipeline.job import process_meeting  # noqa: E402
from meetrec.store.db import Store  # noqa: E402
from meetrec.store.voices import VoiceStore  # noqa: E402

FOUR_URL = "https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-segmentation-models/0-four-speakers-zh.wav"


def cut(track: np.ndarray, spec: str) -> np.ndarray:
    parts = []
    for part in spec.split(","):
        a, b = (float(x) for x in part.split("-"))
        parts.append(track[int(a * RATE) : int(b * RATE)])
    return np.concatenate(parts)


mic = load_tracks(Path(sys.argv[1]))[0]
four_path = Path(tempfile.gettempdir()) / "meetrec_four_speakers.wav"
if not four_path.exists():
    dz._download(FOUR_URL, four_path)
with wave.open(str(four_path), "rb") as w:
    four = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float32) / 32768
half = len(four) // 2

work = Path(tempfile.mkdtemp(prefix="meetrec_voices_"))
store = Store(work / "meetrec.db")
voices = VoiceStore(work / "voices.db")
settings = replace(Settings.load(), stt_engine="local", llm_engine="none", languages="fr,en,ar,zh",
                   export_docx=False, voice_recognition=True)


def meeting(label: str, mic_audio: np.ndarray, sys_audio: np.ndarray) -> int:
    folder = work / label
    folder.mkdir()
    n = max(len(mic_audio), len(sys_audio))
    # Le micro parle après le son du PC, comme deux personnes qui se répondent
    mic_track = np.concatenate([np.zeros(len(sys_audio), dtype=np.float32), mic_audio])
    sys_track = np.concatenate([sys_audio, np.zeros(len(mic_audio), dtype=np.float32)])
    for name, track in ((MIC_PCM, mic_track), (SYS_PCM, sys_track)):
        (folder / name).write_bytes((np.clip(track, -1, 1) * 32767).astype("<i2").tobytes())
    mid = store.create_meeting(f"Réunion {label}", "2026-11-16T10:00:00", str(folder))
    store.update_meeting(mid, duration=(len(mic_track)) / RATE, status="recorded")
    process_meeting(mid, settings, store, lambda _m: None, voices_store=voices)
    return mid


def show(mid: int) -> None:
    m = store.get_meeting(mid)
    saved = voices.meeting(m["folder"])
    for key, name in store.speakers(mid).items():
        auto = saved.get(key, (None, "", ""))[2]
        print(f"  {key:6} → {name:18} {'(reconnu automatiquement)' if auto else ''}")
    print("  " + "\n  ".join(speaking_time_lines(transcript_rows(store, mid)) or ["(un seul locuteur)"]))


print("=== Réunion A (aucune voix connue)")
a = meeting("A", cut(mic, sys.argv[2]), four[:half])
show(a)
saved = voices.meeting(store.get_meeting(a)["folder"])
names = {}
for i, key in enumerate(k for k in store.speakers(a) if k.startswith("sys")):
    names[key] = f"Personne {chr(65 + i)}"
for key in (k for k in store.speakers(a) if k.startswith("mic")):
    names[key] = "Yassine"
for key, name in names.items():  # ce que fait l'historique quand on renomme un locuteur
    store.rename_speaker(a, key, name)
    if key in saved:
        voices.enroll(name, saved[key][0], saved[key][1])
print("  Voix mémorisées :", ", ".join(p.name for p in voices.profiles()))

print("\n=== Réunion B (autres extraits, mêmes personnes)")
b = meeting("B", cut(mic, sys.argv[3]), four[half:])
show(b)

print("\n=== Ressemblance entre les locuteurs de B et les voix mémorisées")
profiles = voices.profiles()
saved_b = voices.meeting(store.get_meeting(b)["folder"])
print("  " + " " * 8 + " ".join(f"{p.name:>11}" for p in profiles))
for key, (emb, _model, _auto) in saved_b.items():
    print(f"  {key:8}" + " ".join(f"{dz.similarity(emb, p.embedding):11.2f}" for p in profiles))
mic_names = [n for k, n in store.speakers(b).items() if k.startswith("mic")]
sys_names = [n for k, n in store.speakers(b).items() if k.startswith("sys")]
print("\nUtilisateur reconnu sur le micro :", mic_names == ["Yassine"])
print("Aucune autre personne prise pour l'utilisateur :", "Yassine" not in sys_names)
