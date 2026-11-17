"""Interface commune des moteurs de transcription."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable, Protocol

import numpy as np

Progress = Callable[[float], None]  # fraction entre 0 et 1

_ARABIC = re.compile(r"[؀-ۿݐ-ݿ]")


class TranscriptionError(RuntimeError):
    pass


@dataclass
class Segment:
    start: float
    end: float
    text: str
    track: str = ""      # "mic" | "sys"
    speaker: str = ""    # clé de locuteur, ex. "mic:0"
    lang: str = ""
    text_fr: str = ""


def is_arabic(text: str) -> bool:
    """Vrai si le texte est majoritairement en écriture arabe (darija ou arabe standard)."""
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return False
    return len(_ARABIC.findall(text)) / len(letters) > 0.4


# Phrases que Whisper invente sur du bruit ou une voix lointaine : génériques de sous-titres
# appris sur des vidéos. Elles ne sont jamais dites en réunion sous cette forme.
_CREDITS = re.compile(
    r"^\W*(sous-titr(age|es)\b.*|merci d'avoir regardé.*|thanks? (you )?for watching.*|subtitles by.*"
    r"|.*amara\.org.*|ترجمة .*|اشتركوا في القناة.*)$",
    re.IGNORECASE,
)


def is_credit_line(text: str) -> bool:
    """Vrai pour un générique de sous-titres inventé par Whisper (« Sous-titrage Société Radio-Canada »…)."""
    return bool(_CREDITS.match(text.strip()))


def is_silent(audio: np.ndarray) -> bool:
    return len(audio) == 0 or float(np.abs(audio).max()) < 0.004


def normalize_level(audio: np.ndarray, target: float = 0.1, max_gain: float = 12.0) -> np.ndarray:
    """Amplifie un enregistrement trop faible (micro lointain en salle) pour que la parole atteigne un niveau
    efficace `target`. Le gain est plafonné (`max_gain`, 12 = +21 dB) et les crêtes sont écrêtées à 0,99."""
    voiced = np.abs(audio[np.abs(audio) > 0.004]) if len(audio) else audio
    if len(voiced) < 1600:
        return audio
    level = float(np.sqrt(np.mean(voiced.astype(np.float64) ** 2)))
    gain = min(max_gain, target / max(level, 1e-6))
    if gain <= 1.2:
        return audio
    return np.clip(audio * gain, -0.99, 0.99).astype(np.float32)


class Transcriber(Protocol):
    name: str

    def transcribe(self, audio: np.ndarray, progress: Progress) -> list[Segment]:
        """audio : float32 mono 16 kHz. Renvoie des segments horodatés (secondes)."""
        ...

    def close(self) -> None: ...
