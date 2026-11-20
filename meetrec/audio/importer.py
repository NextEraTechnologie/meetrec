"""Importe un fichier audio quelconque (enregistrement du navigateur ou du téléphone : webm, m4a, mp3, wav…)
comme piste d'une réunion. Le fichier est converti en PCM mono 16 kHz, compressé ensuite par encode_folder."""
from __future__ import annotations

from pathlib import Path

import av

from . import MIC_PCM, RATE, SYS_PCM


def import_audio(source: Path, folder: Path, track: str = "mic") -> float:
    """Écrit la piste « mic » ou « sys » de la réunion. Renvoie sa durée en secondes."""
    if track not in ("mic", "sys"):
        raise ValueError("piste inconnue : " + track)
    folder.mkdir(parents=True, exist_ok=True)
    destination = folder / (MIC_PCM if track == "mic" else SYS_PCM)
    resampler = av.AudioResampler(format="s16", layout="mono", rate=RATE)
    written = 0
    try:
        with av.open(str(source)) as container, open(destination, "wb") as out:
            if not container.streams.audio:
                raise ValueError("Ce fichier ne contient pas de son.")
            for frame in container.decode(audio=0):
                for piece in resampler.resample(frame):
                    data = piece.to_ndarray().tobytes()
                    out.write(data)
                    written += len(data)
            for piece in resampler.resample(None):
                data = piece.to_ndarray().tobytes()
                out.write(data)
                written += len(data)
    except av.error.FFmpegError as exc:
        destination.unlink(missing_ok=True)
        raise ValueError(f"Fichier audio illisible : {exc}") from exc
    return written / 2 / RATE
