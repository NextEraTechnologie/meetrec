"""Enregistrement simultané du micro et du son du PC en deux pistes (Windows : WASAPI loopback ; macOS : voir recorder_mac).

Chaque piste est écrite au fil de l'eau en PCM brut 16 kHz mono (sans en-tête,
donc lisible même après un plantage). Les deux pistes partagent la même
horloge : le loopback WASAPI n'émet rien pendant les silences, les trous sont
donc comblés par du silence pour garder les pistes synchrones.
"""
from __future__ import annotations

import queue
import sys
import threading
import time
from pathlib import Path

import numpy as np
import soxr

from . import MIC_PCM, RATE, SYS_PCM

GAP_TOLERANCE = int(0.15 * RATE)  # au-delà, un retard est considéré comme un trou à combler


class RecorderError(RuntimeError):
    pass


def list_microphones() -> list[str]:
    if sys.platform == "darwin":
        from .recorder_mac import list_microphones as mac_microphones

        return mac_microphones()
    import pyaudiowpatch as pyaudio

    pa = pyaudio.PyAudio()
    try:
        wasapi = pa.get_host_api_info_by_type(pyaudio.paWASAPI)["index"]
        names = []
        for i in range(pa.get_device_count()):
            d = pa.get_device_info_by_index(i)
            if d["hostApi"] == wasapi and d["maxInputChannels"] > 0 and not d.get("isLoopbackDevice"):
                names.append(d["name"])
        return names
    finally:
        pa.terminate()


def _default_endpoint_ids() -> tuple[str, str]:
    """Identifiants des périphériques de sortie et d'entrée par défaut (pour détecter un changement)."""
    import comtypes
    from pycaw.constants import CLSID_MMDeviceEnumerator
    from pycaw.pycaw import IMMDeviceEnumerator

    enum = comtypes.CoCreateInstance(CLSID_MMDeviceEnumerator, IMMDeviceEnumerator, comtypes.CLSCTX_INPROC_SERVER)
    ids = []
    for flow in (0, 1):  # eRender, eCapture
        try:
            ids.append(enum.GetDefaultAudioEndpoint(flow, 0).GetId())
        except Exception:
            ids.append("")
    return ids[0], ids[1]


class _Track:
    def __init__(self, path: Path):
        self.file = open(path, "ab")
        self.frames = path.stat().st_size // 2
        self._resampler: soxr.ResampleStream | None = None
        self._src_rate = 0

    def pad_to(self, frame: int) -> None:
        gap = frame - self.frames
        if gap > 0:
            self.file.write(b"\x00\x00" * gap)
            self.frames += gap

    def write(self, t_start: float, data: bytes, channels: int, rate: int) -> None:
        x = np.frombuffer(data, dtype=np.int16)
        if channels > 1:
            x = x[: len(x) // channels * channels].reshape(-1, channels).mean(axis=1)
        x = x.astype(np.float32) / 32768.0
        if rate != self._src_rate:
            self._resampler = soxr.ResampleStream(rate, RATE, 1, dtype="float32")
            self._src_rate = rate
        y = self._resampler.resample_chunk(x)
        expected = int(t_start * RATE)
        if expected - self.frames > GAP_TOLERANCE:
            self.pad_to(expected)
        pcm = (np.clip(y, -1.0, 1.0) * 32767.0).astype("<i2")
        self.file.write(pcm.tobytes())
        self.frames += len(pcm)

    def close(self) -> None:
        self.file.close()


class Recorder:
    """États : idle → recording ⇄ paused → idle."""

    def __init__(self) -> None:
        self.state = "idle"
        self.mic_muted = False  # micro coupé : seul le son du PC est enregistré
        self.sources: dict[str, str] = {}  # piste → nom du périphérique utilisé
        self._pa: pyaudio.PyAudio | None = None
        self._streams: list = []
        self._tracks: dict[str, _Track] = {}
        self._queue: queue.Queue = queue.Queue()
        self._levels: dict[str, tuple[float, float]] = {}
        self._lock = threading.RLock()
        self._accumulated = 0.0
        self._resumed_at = 0.0
        self._mic_name = ""
        self._writer: threading.Thread | None = None
        self._watcher: threading.Thread | None = None
        self._stop_watch = threading.Event()

    # --- horloge active (hors pauses) ---
    def elapsed(self) -> float:
        # Sans verrou : appelé depuis les callbacks audio, qui ne doivent jamais
        # attendre le fil qui ferme les flux (sinon interblocage à l'arrêt).
        if self.state == "recording":
            return self._accumulated + time.perf_counter() - self._resumed_at
        return self._accumulated

    def levels(self) -> tuple[float, float]:
        """Niveaux crête récents (micro, son du PC) entre 0 et 1."""
        now = time.monotonic()
        out = []
        for name in ("mic", "sys"):
            peak, at = self._levels.get(name, (0.0, 0.0))
            out.append(peak if now - at < 0.3 else 0.0)
        return out[0], out[1]

    # --- cycle de vie ---
    def start(self, folder: Path, mic_name: str = "") -> None:
        if self.state != "idle":
            raise RecorderError("Un enregistrement est déjà en cours.")
        folder.mkdir(parents=True, exist_ok=True)
        self._mic_name = mic_name
        self._tracks = {"mic": _Track(folder / MIC_PCM), "sys": _Track(folder / SYS_PCM)}
        self._queue = queue.Queue()
        self._accumulated = 0.0
        try:
            self._open_streams()
        except Exception:
            self._close_streams()
            for t in self._tracks.values():
                t.close()
            raise
        with self._lock:
            self._resumed_at = time.perf_counter()
            self.state = "recording"
        self._writer = threading.Thread(target=self._writer_loop, name="meetrec-writer", daemon=True)
        self._writer.start()
        self._stop_watch.clear()
        self._watcher = threading.Thread(target=self._watch_loop, name="meetrec-devices", daemon=True)
        self._watcher.start()

    def pause(self) -> None:
        with self._lock:
            if self.state == "recording":
                self._accumulated += time.perf_counter() - self._resumed_at
                self.state = "paused"

    def resume(self) -> None:
        with self._lock:
            if self.state == "paused":
                self._resumed_at = time.perf_counter()
                self.state = "recording"

    def stop(self) -> float:
        """Arrête et renvoie la durée enregistrée (secondes, hors pauses)."""
        if self.state == "idle":
            return 0.0
        self.pause()
        duration = self.elapsed()
        self._stop_watch.set()
        if self._watcher:
            self._watcher.join(timeout=5)
        with self._lock:
            self._close_streams()
        self._queue.put(None)
        if self._writer:
            self._writer.join(timeout=30)
        total = int(duration * RATE)
        for t in self._tracks.values():
            t.pad_to(total)
            t.close()
        self._tracks = {}
        self.state = "idle"
        return duration

    # --- flux audio ---
    def _open_streams(self) -> None:
        import pyaudiowpatch as pyaudio

        self._pa = pa = pyaudio.PyAudio()
        self.sources = {}
        wasapi = pa.get_host_api_info_by_type(pyaudio.paWASAPI)

        mic = None
        if self._mic_name:
            for i in range(pa.get_device_count()):
                d = pa.get_device_info_by_index(i)
                if (
                    d["hostApi"] == wasapi["index"]
                    and d["maxInputChannels"] > 0
                    and not d.get("isLoopbackDevice")
                    and d["name"] == self._mic_name
                ):
                    mic = d
                    break
        if mic is None and wasapi["defaultInputDevice"] >= 0:
            mic = pa.get_device_info_by_index(wasapi["defaultInputDevice"])

        loopback = None
        try:
            loopback = pa.get_default_wasapi_loopback()
        except Exception:
            loopback = None

        for name, dev in (("mic", mic), ("sys", loopback)):
            if dev is None:
                continue
            try:
                self._streams.append(self._open(name, dev))
                self.sources[name] = dev["name"]
            except Exception:
                continue
        if not self._streams:
            raise RecorderError("Aucun périphérique audio utilisable (ni micro ni sortie audio).")

    def _open(self, name: str, dev: dict):
        import pyaudiowpatch as pyaudio

        rate = int(dev["defaultSampleRate"])
        channels = max(1, int(dev["maxInputChannels"]))

        def callback(in_data, frame_count, time_info, status):
            self._on_audio(name, in_data, channels, rate, frame_count)
            return None, pyaudio.paContinue

        return self._pa.open(
            format=pyaudio.paInt16,
            channels=channels,
            rate=rate,
            input=True,
            input_device_index=dev["index"],
            frames_per_buffer=max(256, rate // 20),
            stream_callback=callback,
        )

    def _on_audio(self, name: str, data: bytes, channels: int, rate: int, frames: int) -> None:
        """Un bloc audio reçu d'un périphérique (appelé depuis le fil audio : ne doit jamais bloquer)."""
        if name == "mic" and self.mic_muted:
            # Micro coupé : rien n'est écrit. La piste est comblée de silence à la reprise ou à l'arrêt.
            self._levels[name] = (0.0, time.monotonic())
            return
        samples = np.frombuffer(data[: len(data) // 2 * 2], dtype=np.int16)
        peak = float(np.abs(samples).max()) / 32768.0 if len(samples) else 0.0
        self._levels[name] = (peak, time.monotonic())
        if self.state == "recording":
            t_start = self.elapsed() - frames / rate
            self._queue.put((name, t_start, data, channels, rate))

    def _close_streams(self) -> None:
        for s in self._streams:
            try:
                s.stop_stream()
                s.close()
            except Exception:
                pass
        self._streams = []
        if self._pa is not None:
            try:
                self._pa.terminate()
            except Exception:
                pass
            self._pa = None

    def _writer_loop(self) -> None:
        last_flush = time.monotonic()
        while True:
            item = self._queue.get()
            if item is None:
                break
            name, t_start, data, channels, rate = item
            track = self._tracks.get(name)
            if track is not None:
                track.write(max(0.0, t_start), data, channels, rate)
            if time.monotonic() - last_flush > 2.0:
                for t in self._tracks.values():
                    t.file.flush()
                last_flush = time.monotonic()

    def _watch_loop(self) -> None:
        """Rouvre les flux si le périphérique par défaut change (casque branché, etc.)."""
        try:
            import comtypes

            comtypes.CoInitialize()
            current = _default_endpoint_ids()
        except Exception:
            return
        while not self._stop_watch.wait(2.0):
            try:
                now = _default_endpoint_ids()
            except Exception:
                continue
            if now != current:
                current = now
                time.sleep(0.5)  # laisse Windows finir la bascule
                with self._lock:
                    if self.state == "idle":
                        return
                    self._close_streams()
                    try:
                        self._open_streams()
                    except Exception:
                        pass


def recorded_duration(folder: Path) -> float:
    """Durée d'après la taille des fichiers PCM (sert à la reprise après plantage)."""
    sizes = [(folder / n).stat().st_size for n in (MIC_PCM, SYS_PCM) if (folder / n).exists()]
    return max(sizes, default=0) / 2 / RATE

def make_recorder() -> Recorder:
    """L'enregistreur de la plateforme : WASAPI sous Windows, CoreAudio + ScreenCaptureKit sous macOS."""
    if sys.platform == "darwin":
        from .recorder_mac import MacRecorder

        return MacRecorder()
    return Recorder()
