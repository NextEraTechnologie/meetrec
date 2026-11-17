"""Transcription cloud via toute API compatible OpenAI (/audio/transcriptions).

Fonctionne avec OpenAI, Groq et les fournisseurs qui exposent le même point
d'accès : il suffit de changer l'URL de base, le modèle et la clé dans les réglages.
L'audio est envoyé par tranches de quelques minutes compressées en Opus.
"""
from __future__ import annotations

import io
from fractions import Fraction

import av
import httpx
import numpy as np

from ...audio import RATE
from .base import Progress, Segment, TranscriptionError, is_arabic, is_silent

CHUNK_SECONDS = 300


def _encode_opus(audio: np.ndarray) -> bytes:
    buf = io.BytesIO()
    with av.open(buf, "w", format="ogg") as out:
        stream = out.add_stream("libopus", rate=RATE, layout="mono")
        stream.bit_rate = 32000
        pcm = (np.clip(audio, -1.0, 1.0) * 32767.0).astype(np.int16).reshape(1, -1)
        frame = av.AudioFrame.from_ndarray(np.ascontiguousarray(pcm), format="s16", layout="mono")
        frame.sample_rate = RATE
        frame.time_base = Fraction(1, RATE)
        frame.pts = 0
        for packet in stream.encode(frame):
            out.mux(packet)
        for packet in stream.encode(None):
            out.mux(packet)
    return buf.getvalue()


class OpenAICompatibleTranscriber:
    def __init__(self, base_url: str, model: str, api_key: str):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.name = f"cloud:{model}"

    def _request(self, client: httpx.Client, data: bytes, verbose: bool) -> dict:
        form = {"model": self.model, "response_format": "verbose_json" if verbose else "json"}
        resp = client.post(
            f"{self.base_url}/audio/transcriptions",
            headers={"Authorization": f"Bearer {self.api_key}"},
            data=form,
            files={"file": ("audio.ogg", data, "audio/ogg")},
        )
        if resp.status_code == 401:
            raise TranscriptionError("Clé API cloud refusée (401).")
        if resp.status_code >= 400:
            raise httpx.HTTPStatusError(resp.text[:300], request=resp.request, response=resp)
        return resp.json()

    def transcribe(self, audio: np.ndarray, progress: Progress) -> list[Segment]:
        out: list[Segment] = []
        step = CHUNK_SECONDS * RATE
        verbose = True
        try:
            with httpx.Client(timeout=httpx.Timeout(300.0, connect=15.0)) as client:
                for pos in range(0, len(audio), step):
                    chunk = audio[pos : pos + step]
                    offset = pos / RATE
                    if not is_silent(chunk):
                        data = _encode_opus(chunk)
                        try:
                            result = self._request(client, data, verbose)
                        except httpx.HTTPStatusError as exc:
                            # Certains modèles n'acceptent pas verbose_json (pas d'horodatage par segment)
                            if verbose and exc.response.status_code == 400:
                                verbose = False
                                result = self._request(client, data, verbose)
                            else:
                                raise
                        segs = result.get("segments") or []
                        if segs:
                            for s in segs:
                                text = (s.get("text") or "").strip()
                                if text:
                                    out.append(Segment(offset + float(s["start"]), offset + float(s["end"]), text,
                                                       lang="ar" if is_arabic(text) else ""))
                        else:
                            text = (result.get("text") or "").strip()
                            if text:
                                out.append(Segment(offset, offset + len(chunk) / RATE, text,
                                                   lang="ar" if is_arabic(text) else ""))
                    progress(min(1.0, (pos + step) / max(len(audio), 1)))
        except httpx.HTTPStatusError as exc:
            raise TranscriptionError(f"Erreur de l'API cloud ({exc.response.status_code}) : {exc}") from exc
        except httpx.HTTPError as exc:
            raise TranscriptionError(f"API cloud injoignable : {exc}") from exc
        return out

    def close(self) -> None:
        pass
