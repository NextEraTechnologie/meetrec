"""Diagnostic : phrase mêlant plusieurs langues sans pause.

Colle bout à bout des extraits d'une piste (sans silence entre eux), puis transcrit le
résultat avec le moteur local et affiche la langue retenue pour chaque tranche.

Usage : uv run python tools/probe_mixed.py <dossier> "8.1-9.8:fr,10.5-12.8:ar,17.5-21.1:en"
"""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from meetrec.audio import RATE  # noqa: E402
from meetrec.audio.encode import load_tracks  # noqa: E402
from meetrec.config import Settings  # noqa: E402
from meetrec.pipeline.transcribe import make_transcriber  # noqa: E402

mic = load_tracks(Path(sys.argv[1]))[0]
spans = []
for part in sys.argv[2].split(","):
    times, _, label = part.partition(":")
    a, b = (float(x) for x in times.split("-"))
    spans.append((a, b, label or "?"))
audio = np.concatenate([mic[int(a * RATE) : int(b * RATE)] for a, b, _ in spans])
pos = 0.0
print(f"Audio collé : {len(audio) / RATE:.1f} s. Vérité :")
for a, b, label in spans:
    print(f"  {pos:5.1f} → {pos + b - a:5.1f}  {label}")
    pos += b - a

settings = Settings.load()
settings.stt_engine = "local"
if "--full" in sys.argv:
    # Chaîne complète (transcription, locuteurs, traduction, compte rendu) dans un dossier temporaire
    import tempfile

    from meetrec.audio import MIC_PCM
    from meetrec.pipeline.job import process_meeting
    from meetrec.store.db import Store

    work = Path(tempfile.mkdtemp(prefix="meetrec_mixed_"))
    folder = work / "reunion"
    folder.mkdir()
    (folder / MIC_PCM).write_bytes((np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes())
    store = Store(work / "meetrec.db")
    mid = store.create_meeting("Phrase mêlant trois langues", "2026-11-16T10:00:00", str(folder))
    store.update_meeting(mid, duration=len(audio) / RATE, status="recorded")
    from meetrec.store.voices import VoiceStore

    warning = process_meeting(mid, settings, store, lambda _m: None, voices_store=VoiceStore(work / "voices.db"))
    print("\nSegments :")
    for g in store.list_segments(mid):
        print(f"  {g['start']:5.1f} [{g['lang']}] {g['text']}" + (f"\n{'':12}→ FR : {g['text_fr']}" if g["text_fr"] else ""))
    print("\nAvertissement :", warning or "aucun")
    print("\n" + (folder / "compte-rendu.md").read_text(encoding="utf-8").split("## Transcription")[1])
    sys.exit(0)
import time  # noqa: E402

from meetrec.pipeline.transcribe.local_whisper import free_vram_mb  # noqa: E402

for arg in sys.argv:
    if arg.startswith("--device="):
        settings.whisper_device = arg.split("=")[1]
print(f"Mémoire GPU libre : {free_vram_mb()} Mo ; calcul demandé : {settings.whisper_device}")
transcriber = make_transcriber(settings)
transcriber.trace = []
t0 = time.time()
segments = transcriber.transcribe(audio, lambda _f: None)
print(f"Mémoire GPU libre après la transcription, modèles libérés : {free_vram_mb()} Mo")
print(f"{transcriber.name} — {time.time() - t0:.1f} s pour {len(audio) / RATE:.1f} s d'audio. {transcriber.notice}")
print("\nTranches :")
for a, b, lang, margin in transcriber.trace:
    print(f"  {a:5.1f} → {b:5.1f}  {lang}  (marge {'sûre' if margin == float('inf') else f'{margin:.2f}'})")
print("\nTranscription :")
for s in segments:
    print(f"  {s.start:5.1f} → {s.end:5.1f} [{s.lang}] {s.text}")
