"""Mesure la vitesse de l'analyse (transcription + voix) sur CETTE machine, par étape.

À lancer sur le GPU visé (VPS, pod RunPod…) avant de choisir un fournisseur :
    python -m tools.bench_pipeline <dossier contenant audio.opus> [--no-diarize]
Affiche le temps de chaque étape et le rapport durée de l'audio / temps de calcul.
"""
from __future__ import annotations

import argparse
import sys
import time
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from meetrec.audio.encode import load_tracks  # noqa: E402
from meetrec.config import Settings  # noqa: E402
from meetrec.pipeline.analyze import LocalAnalyzer  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path, help="dossier contenant audio.opus")
    parser.add_argument("--no-diarize", action="store_true")
    parser.add_argument("--device", default="auto", help="auto | cuda | cpu")
    args = parser.parse_args()
    mic, sysb = load_tracks(args.folder)
    seconds = max(len(mic), len(sysb)) / 16000
    settings = replace(Settings.load(), diarize=not args.no_diarize, whisper_device=args.device)
    start, last, marks = time.time(), "", []

    def report(message: str) -> None:
        nonlocal last
        stage = message.split(":")[0].split("…")[0]
        if stage != last:
            marks.append((time.time() - start, stage))
            last = stage
            print(f"[{time.time() - start:6.1f} s] {message}")

    analysis = LocalAnalyzer(settings).analyze(args.folder, report)
    total = time.time() - start
    print(f"\nMoteur : {analysis.engine}")
    print(f"Audio : {seconds:.0f} s ({seconds / 60:.1f} min) — calcul : {total:.0f} s — {seconds / total:.1f}× le temps réel")
    for (t0, name), nxt in zip(marks, [m[0] for m in marks[1:]] + [total]):
        print(f"  {name:<34} {nxt - t0:6.1f} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
