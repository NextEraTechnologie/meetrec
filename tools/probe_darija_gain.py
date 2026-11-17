"""Compare le darija transcrit avant/après normalisation du volume sur un extrait (GPU, ~2 min).

Usage : uv run python tools/probe_darija_gain.py <dossier réunion> <début s> <fin s>
Ne modifie aucune réunion.
"""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from meetrec.audio.encode import load_tracks  # noqa: E402
from meetrec.pipeline.transcribe import DEFAULT_DARIJA_MODEL  # noqa: E402
from meetrec.pipeline.transcribe.base import normalize_level  # noqa: E402

folder, a, b = Path(sys.argv[1]), float(sys.argv[2]), float(sys.argv[3])
mic = load_tracks(folder)[0][int(a * 16000): int(b * 16000)]
from meetrec.pipeline.transcribe.local_whisper import _add_cuda_dll_dirs  # noqa: E402

_add_cuda_dll_dirs()
from faster_whisper import WhisperModel  # noqa: E402

model = WhisperModel(str(DEFAULT_DARIJA_MODEL), device="cuda", compute_type="int8_float16")
for label, audio in (("original", mic), ("normalisé", normalize_level(mic))):
    print(f"--- {label} (crête {np.abs(audio).max():.3f})")
    segs, _ = model.transcribe(audio, language="ar", vad_filter=True, condition_on_previous_text=False, beam_size=5)
    for s in segs:
        print(f"{a + s.start:6.1f}  {s.text.strip()}")
