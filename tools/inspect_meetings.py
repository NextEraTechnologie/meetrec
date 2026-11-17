"""Affiche les réglages actifs et les transcriptions enregistrées (diagnostic).

Usage : uv run python tools/inspect_meetings.py [nombre de segments par réunion]
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from meetrec.config import SECRET_ANTHROPIC, SECRET_CLOUD_STT, Settings, get_secret  # noqa: E402
from meetrec.store.db import Store  # noqa: E402

limit = int(sys.argv[1]) if len(sys.argv) > 1 else 40
s = Settings.load()
print(f"Transcription : {s.stt_engine} ({s.whisper_model}, {s.whisper_device}) | compte rendu : {s.llm_engine}")
print(f"Clé Anthropic : {'oui' if get_secret(SECRET_ANTHROPIC) else 'non'} | clé cloud : {'oui' if get_secret(SECRET_CLOUD_STT) else 'non'}")
store = Store(Path(s.data_dir) / "meetrec.db")
for m in store.list_meetings():
    print(f"\n--- #{m['id']} {m['title']} | {m['status']} | {m['duration']:.0f} s | {m['engine']}")
    print(f"    dossier : {m['folder']}")
    if m["error"]:
        print(f"    avertissement : {m['error']}")
    print(f"    compte rendu : {len(m['summary_md'])} caractères")
    for g in store.list_segments(m["id"])[:limit]:
        fr = f"  → FR : {g['text_fr'][:80]}" if g["text_fr"] else ""
        print(f"  {g['start']:7.1f} {g['speaker']:6} [{g['lang'] or '--'}] {g['text'][:120]}{fr}")
