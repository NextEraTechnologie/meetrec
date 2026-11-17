"""Diagnostic : transcrit un dossier de réunion avec le moteur local, sans toucher à la base.

Usage : uv run python tools/transcribe_folder.py <dossier> [modèle principal] [modèle darija] [--fr]
  --fr : traduit aussi les passages en darija avec le modèle local (s'il est installé)
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from meetrec.audio.encode import load_tracks  # noqa: E402
from meetrec.config import Settings  # noqa: E402
from meetrec.pipeline import translate_local  # noqa: E402
from meetrec.pipeline.transcribe.base import is_silent  # noqa: E402
from meetrec.pipeline.transcribe.local_whisper import LocalWhisperTranscriber  # noqa: E402

args = [a for a in sys.argv[1:] if not a.startswith("--")]
settings = Settings.load()
folder = Path(args[0])
main = args[1] if len(args) > 1 else settings.whisper_model
darija = args[2] if len(args) > 2 else settings.darija_model
transcriber = LocalWhisperTranscriber(main, settings.whisper_device, settings.languages, darija)
translator = translate_local.LocalTranslator() if "--fr" in sys.argv and translate_local.available() else None
for name, audio in zip(("micro", "son du PC"), load_tracks(folder)):
    if is_silent(audio):
        print(f"[{name}] silencieux")
        continue
    t0 = time.time()
    segments = transcriber.transcribe(audio, lambda _f: None)
    print(f"[{name}] {transcriber.name} — {time.time() - t0:.1f} s")
    for s in segments:
        line = f"  {s.start:6.1f} → {s.end:6.1f} [{s.lang}] {s.text}"
        if translator and s.lang == "ar":
            line += f"\n{'':20}FR : {translator.translate([s.text], 'ar')[0]}"
        print(line)
