"""Analyse audio d'une réunion : transcription de chaque piste, puis séparation des voix.

C'est la partie lourde (GPU). Elle s'exécute au choix sur la machine qui traite la réunion
(`LocalAnalyzer`) ou sur un worker GPU distant (`remote.RemoteAnalyzer`, qui fait tourner LocalAnalyzer
de l'autre côté). Le résultat est sérialisable en JSON pour voyager entre les deux.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import numpy as np

from ..audio.encode import load_tracks
from ..config import Settings
from .transcribe.base import Segment, is_silent, normalize_level

Report = Callable[[str], None]
TRACKS = ("mic", "sys")
TRACK_LABELS = {"mic": "micro", "sys": "son du PC"}


@dataclass
class TrackResult:
    segments: list[Segment] = field(default_factory=list)   # locuteurs attribués (« mic:0 »…), phrases proches jointes
    voices: dict[str, np.ndarray] = field(default_factory=dict)  # empreintes : {« mic:0 » : vecteur}


@dataclass
class Analysis:
    tracks: dict[str, TrackResult] = field(default_factory=dict)
    model: str = ""     # modèle d'empreintes vocales utilisé
    engine: str = ""    # nom du moteur de transcription
    notice: str = ""    # avertissement (GPU saturé…)


def analysis_to_json(a: Analysis) -> dict:
    return {
        "model": a.model, "engine": a.engine, "notice": a.notice,
        "tracks": {
            name: {
                "segments": [dict(start=s.start, end=s.end, text=s.text, track=s.track, speaker=s.speaker, lang=s.lang,
                                  text_fr=s.text_fr) for s in t.segments],
                "voices": {k: np.asarray(v, dtype=np.float32).tolist() for k, v in t.voices.items()},
            }
            for name, t in a.tracks.items()
        },
    }


def analysis_from_json(data: dict) -> Analysis:
    tracks = {}
    for name, t in data.get("tracks", {}).items():
        tracks[name] = TrackResult(
            [Segment(**s) for s in t.get("segments", [])],
            {k: np.asarray(v, dtype=np.float32) for k, v in t.get("voices", {}).items()},
        )
    return Analysis(tracks, data.get("model", ""), data.get("engine", ""), data.get("notice", ""))


class LocalAnalyzer:
    """Transcrit et sépare les voix sur cette machine."""

    def __init__(self, settings: Settings):
        self.settings = settings

    def analyze(self, folder: Path, report: Report) -> Analysis:
        from concurrent.futures import ThreadPoolExecutor

        from .diarize import VoiceEmbedder, diarize, refine
        from .merge import assign_speakers
        from .transcribe import make_transcriber
        from .transcribe.local_whisper import join_close_segments

        settings = self.settings
        tracks = dict(zip(TRACKS, load_tracks(folder)))  # folder contient audio.opus
        transcriber = make_transcriber(settings)
        segments: dict[str, list[Segment]] = {t: [] for t in TRACKS}

        def voices_of(track: str):
            """Séparation des voix d'une piste (processeur) : regroupement fin, puis fusion des groupes de même empreinte."""
            report(f"Voix ({TRACK_LABELS[track]}) : analyse en parallèle…")
            try:
                embedder = VoiceEmbedder()
                turns = diarize(tracks[track], threshold=settings.voice_cluster_threshold)
                turns, found = refine(tracks[track], turns, embedder, settings.voice_merge_threshold)
                return turns, {f"{track}:{speaker}": emb for speaker, emb in found.items()}, embedder.model
            except Exception as exc:  # l'analyse des voix ne doit pas faire perdre la transcription
                report(f"Séparation des locuteurs indisponible : {exc}")
                return [], {}, ""

        # Le GPU transcrit une piste pendant que le processeur analyse les voix de la précédente
        pool = ThreadPoolExecutor(len(TRACKS))
        voices_jobs = {}
        try:
            try:
                for track, audio in tracks.items():
                    if is_silent(audio):
                        continue
                    last = [-1]

                    def on_progress(fraction: float, track=track, last=last) -> None:
                        pct = int(fraction * 100)
                        if pct != last[0]:
                            last[0] = pct
                            report(f"Transcription ({TRACK_LABELS[track]}) : {pct} %")

                    report(f"Transcription ({TRACK_LABELS[track]})…")
                    # Micro lointain (réunion en salle) : amplifié pour la reconnaissance vocale seulement,
                    # ce qui évite boucles et mots inventés sur les enregistrements faibles
                    segments[track] = transcriber.transcribe(normalize_level(audio), on_progress)
                    if segments[track] and settings.diarize:
                        voices_jobs[track] = pool.submit(voices_of, track)
                engine = transcriber.name
            finally:
                transcriber.close()
            analysis = Analysis(engine=engine, notice=getattr(transcriber, "notice", ""))
            if analysis.notice:
                report(analysis.notice)
            if voices_jobs:
                report("Analyse des voix…")
            for track in TRACKS:
                turns, voices = [], {}
                if track in voices_jobs:
                    turns, voices, model = voices_jobs[track].result()
                    analysis.model = model or analysis.model
                assign_speakers(segments[track], turns, track)
                analysis.tracks[track] = TrackResult(join_close_segments(segments[track]), voices)
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
        return analysis

def make_analyzer(settings: Settings):
    """Analyseur local, ou worker GPU distant si `worker_url` est renseigné."""
    if settings.worker_url:
        from .remote import RemoteAnalyzer

        return RemoteAnalyzer(settings)
    return LocalAnalyzer(settings)
