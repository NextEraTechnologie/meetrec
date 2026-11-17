"""Diagnostic : pour chaque tranche, probabilité de langue détectée et vraisemblance de chaque langue.

Sert à régler le choix de la langue. N'écrit rien dans la base ; résultat dans un fichier temporaire.
Usage : uv run python tools/probe_language_scores.py <dossier de réunion> [secondes à analyser]
"""
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from faster_whisper.audio import pad_or_trim  # noqa: E402
from faster_whisper.vad import VadOptions, get_speech_timestamps  # noqa: E402

from meetrec.audio import RATE  # noqa: E402
from meetrec.audio.encode import load_tracks  # noqa: E402
from meetrec.config import Settings  # noqa: E402
from meetrec.pipeline.transcribe.local_whisper import LocalWhisperTranscriber, cut_at_quiet_points  # noqa: E402

folder = Path(sys.argv[1])
seconds = float(sys.argv[2]) if len(sys.argv) > 2 else 600
settings = Settings.load()
audio = load_tracks(folder)[0][: int(seconds * RATE)]
tr = LocalWhisperTranscriber(settings.whisper_model, settings.whisper_device, settings.languages)
model = tr._model(tr.model_name)
rows = []
for p in get_speech_timestamps(audio, VadOptions(min_silence_duration_ms=400, max_speech_duration_s=25, speech_pad_ms=200)):
    piece = audio[p["start"] : p["end"]]
    cuts = cut_at_quiet_points(piece)
    for a, b in zip(cuts, cuts[1:]):
        part = piece[a:b]
        if len(part) / RATE < 1.0:
            continue
        encoded = model.encode(pad_or_trim(model.feature_extractor(part)))
        probs = {token[2:-2]: prob for token, prob in model.model.detect_language(encoded)[0]}
        rows.append({
            "t": round((p["start"] + a) / RATE, 1), "d": round(len(part) / RATE, 1),
            "top": max(probs, key=probs.get),
            "p": {c: round(probs.get(c, 0.0), 3) for c in tr.languages},
            "ll": {c: round(tr._likelihood(model, encoded, c), 3) for c in tr.languages},
        })
tr.close()
out = Path(tempfile.gettempdir()) / f"meetrec_langscores_{folder.name}.json"
out.write_text(json.dumps(rows), encoding="utf-8")
print(f"{len(rows)} tranches → {out}")
for r in rows:
    best = max(r["ll"], key=r["ll"].get)
    sure = max(r["p"], key=r["p"].get) if max(r["p"].values()) >= 0.9 else ""
    print(f"{r['t']:7.1f} {r['d']:4.1f}s top={r['top']:3} p={r['p']} ll={r['ll']} → {sure or best}{'' if sure else ' (vraisemblance)'}")
