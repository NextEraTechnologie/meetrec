"""Compression des pistes PCM en un fichier Opus stéréo, et relecture pour la transcription."""
from __future__ import annotations

from fractions import Fraction
from pathlib import Path

import av
import numpy as np

from . import AUDIO_FILE, MIC_PCM, RATE, SYS_PCM

_CHUNK = RATE * 10


def _read(f, n: int) -> np.ndarray:
    data = f.read(n * 2) if f else b""
    arr = np.frombuffer(data[: len(data) // 2 * 2], dtype="<i2")
    if len(arr) < n:
        arr = np.concatenate([arr, np.zeros(n - len(arr), dtype="<i2")])
    return arr


def encode_folder(folder: Path, bitrate: int = 48000) -> Path:
    """mic.pcm + system.pcm → audio.opus (gauche = micro, droite = PC). Supprime les PCM si tout s'est bien passé."""
    mic_p, sys_p, dst = folder / MIC_PCM, folder / SYS_PCM, folder / AUDIO_FILE
    sizes = [p.stat().st_size for p in (mic_p, sys_p) if p.exists()]
    if not sizes:
        if dst.exists():
            return dst
        raise FileNotFoundError(f"Aucune piste audio dans {folder}")
    total = max(sizes) // 2
    tmp = dst.with_suffix(".tmp.opus")
    mic_f = open(mic_p, "rb") if mic_p.exists() else None
    sys_f = open(sys_p, "rb") if sys_p.exists() else None
    try:
        with av.open(str(tmp), "w", format="ogg") as out:
            stream = out.add_stream("libopus", rate=RATE, layout="stereo")
            stream.bit_rate = bitrate
            pos = 0
            while pos < total:
                n = min(_CHUNK, total - pos)
                arr = np.ascontiguousarray(np.stack([_read(mic_f, n), _read(sys_f, n)]).astype(np.int16))
                frame = av.AudioFrame.from_ndarray(arr, format="s16p", layout="stereo")
                frame.sample_rate = RATE
                frame.time_base = Fraction(1, RATE)
                frame.pts = pos
                for packet in stream.encode(frame):
                    out.mux(packet)
                pos += n
            for packet in stream.encode(None):
                out.mux(packet)
    finally:
        for f in (mic_f, sys_f):
            if f:
                f.close()
    tmp.replace(dst)
    for p in (mic_p, sys_p):
        p.unlink(missing_ok=True)
    return dst


def load_tracks(folder: Path) -> tuple[np.ndarray, np.ndarray]:
    """Renvoie (micro, son du PC) en float32 16 kHz mono."""
    path = folder / AUDIO_FILE
    left, right = [], []
    resampler = av.AudioResampler(format="fltp", layout="stereo", rate=RATE)
    with av.open(str(path)) as container:
        for frame in container.decode(audio=0):
            for out in resampler.resample(frame):
                arr = out.to_ndarray()
                left.append(arr[0].copy())
                right.append(arr[1].copy())
        for out in resampler.resample(None):
            arr = out.to_ndarray()
            left.append(arr[0].copy())
            right.append(arr[1].copy())
    empty = np.zeros(0, dtype=np.float32)
    return (np.concatenate(left) if left else empty, np.concatenate(right) if right else empty)
