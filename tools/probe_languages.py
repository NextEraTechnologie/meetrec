"""Diagnostic : découpe une piste aux silences, affiche la langue détectée et la transcription de chaque passage.

Usage : uv run python tools/probe_languages.py <dossier de réunion> [mic|sys]
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from faster_whisper import WhisperModel  # noqa: E402
from faster_whisper.vad import VadOptions, get_speech_timestamps  # noqa: E402

from meetrec.audio import RATE  # noqa: E402
from meetrec.audio.encode import load_tracks  # noqa: E402
from meetrec.pipeline.transcribe.local_whisper import _add_cuda_dll_dirs  # noqa: E402

folder = Path(sys.argv[1])
track = sys.argv[2] if len(sys.argv) > 2 else "mic"
audio = load_tracks(folder)[0 if track == "mic" else 1]
_add_cuda_dll_dirs()
model = WhisperModel(sys.argv[3] if len(sys.argv) > 3 else "large-v3-turbo", device="cuda", compute_type="int8_float16")
chunks = get_speech_timestamps(audio, VadOptions(min_silence_duration_ms=400, max_speech_duration_s=25, speech_pad_ms=200))
print(f"{len(audio) / RATE:.1f} s, {len(chunks)} passages")
for c in chunks:
    piece = audio[c["start"] : c["end"]]
    lang, prob, probs = model.detect_language(piece)
    top = ", ".join(f"{k}={v:.2f}" for k, v in probs[:4])
    allowed = {k: v for k, v in probs if k in ("fr", "en", "ar")}
    best = max(allowed, key=allowed.get)
    print(f"\n[{c['start'] / RATE:6.1f} → {c['end'] / RATE:6.1f}] détecté {lang} ({prob:.2f}) | {top} | retenu : {best}")
    for forced, prompt in (("fr", None), ("en", None), ("ar", None), ("ar", "هاد الهضرة بالدارجة المغربية، كنهضرو على الخدمة.")):
        segs, _ = model.transcribe(piece, language=forced, task="transcribe", vad_filter=False,
                                   condition_on_previous_text=False, beam_size=5, initial_prompt=prompt)
        segs = list(segs)
        score = sum(s.avg_logprob for s in segs) / max(len(segs), 1)
        nospeech = max((s.no_speech_prob for s in segs), default=0)
        tag = forced + ("+amorce" if prompt else "")
        print(f"   {tag:10} logprob {score:6.2f} nospeech {nospeech:.2f} : {' '.join(s.text.strip() for s in segs)}")
