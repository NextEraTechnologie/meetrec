"""Enregistreur macOS : micro (CoreAudio via sounddevice) + son du système (ScreenCaptureKit).

macOS ne propose pas de « loopback » : le son des applications (Teams, Zoom, Meet…) est capté par un petit
programme associé, `meetrec-audiotap` (Swift, macos/audiotap), qui écrit sur sa sortie standard du PCM 16 bits mono
16 kHz. Il demande l'autorisation « Enregistrement de l'écran et du son système » au premier lancement.
Sans lui ou sans cette autorisation, seul le micro est enregistré et le widget le signale.
"""
from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import RATE
from .recorder import Recorder, RecorderError

TAP_NAME = "meetrec-audiotap"
TAP_BLOCK = RATE // 10 * 2  # 100 ms de PCM 16 bits mono


def list_microphones() -> list[str]:
    import sounddevice as sd

    return [d["name"] for d in sd.query_devices() if d["max_input_channels"] > 0]


def tap_command() -> list[str] | None:
    """Commande du programme de capture du son système, ou None s'il est introuvable."""
    candidates = []
    if os.environ.get("MEETREC_AUDIOTAP"):
        candidates.append(Path(os.environ["MEETREC_AUDIOTAP"]))
    exe = Path(sys.executable).resolve().parent
    bundle = Path(getattr(sys, "_MEIPASS", exe))
    candidates += [bundle / TAP_NAME, exe / TAP_NAME, exe.parent / "Resources" / TAP_NAME,
                   exe.parent / "Frameworks" / TAP_NAME,
                   Path(__file__).resolve().parents[2] / "macos" / "audiotap" / TAP_NAME]  # exécution depuis les sources
    for path in candidates:
        if path.is_file() and os.access(path, os.X_OK):
            return [str(path)]
    return None


def screen_recording_allowed() -> bool:
    """Autorisation « Enregistrement de l'écran » (nécessaire au son système). La demande s'affiche une seule fois."""
    try:
        from Quartz import CGPreflightScreenCaptureAccess, CGRequestScreenCaptureAccess

        return bool(CGPreflightScreenCaptureAccess() or CGRequestScreenCaptureAccess())
    except Exception:  # noqa: BLE001 — PyObjC absent : on laisse le programme de capture le dire
        return True


class MacRecorder(Recorder):
    def __init__(self) -> None:
        super().__init__()
        self.sys_error = ""  # pourquoi le son système manque, pour le message du widget
        self._mic_stream = None
        self._tap: subprocess.Popen | None = None
        self._tap_thread: threading.Thread | None = None

    # --- flux ---
    def _open_streams(self) -> None:
        self.sources = {}
        self.sys_error = ""
        self._open_mic()
        self._open_tap()
        if not self.sources:
            raise RecorderError("Aucun périphérique audio utilisable (micro refusé ? Réglages Système → Confidentialité).")

    def _open_mic(self) -> None:
        try:
            import sounddevice as sd

            device = self._mic_name or None
            info = sd.query_devices(device, "input")
            rate = int(info["default_samplerate"])

            def callback(indata, frames, _time, _status) -> None:
                self._on_audio("mic", bytes(indata), 1, rate, frames)

            stream = sd.RawInputStream(samplerate=rate, channels=1, dtype="int16", device=device,
                                       blocksize=max(256, rate // 20), callback=callback)
            stream.start()
            self._mic_stream = stream
            self.sources["mic"] = str(info["name"])
        except Exception:  # noqa: BLE001 — pas de micro ou autorisation refusée : on continue avec le son système
            self._mic_stream = None

    def _open_tap(self) -> None:
        command = tap_command()
        if command is None:
            self.sys_error = "programme de capture du son introuvable"
            return
        if not screen_recording_allowed():
            self.sys_error = "autorisez « Enregistrement de l'écran » dans Réglages Système → Confidentialité"
            return
        try:
            proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL)
        except OSError as exc:
            self.sys_error = f"capture du son impossible ({exc})"
            return
        time.sleep(0.5)  # laisse au programme le temps de signaler un refus d'autorisation
        if proc.poll() is not None:
            detail = (proc.stderr.read() or b"").decode("utf-8", errors="replace").strip().splitlines()
            self.sys_error = detail[-1][:160] if detail else f"le programme de capture s'est arrêté (code {proc.returncode})"
            return
        self._tap = proc
        self.sources["sys"] = "Son du système"
        self._tap_thread = threading.Thread(target=self._read_tap, args=(proc,), name="meetrec-audiotap", daemon=True)
        self._tap_thread.start()

    def _read_tap(self, proc: subprocess.Popen) -> None:
        while True:
            data = proc.stdout.read(TAP_BLOCK)
            if not data:
                break
            self._on_audio("sys", data, 1, RATE, len(data) // 2)

    def _close_streams(self) -> None:
        if self._mic_stream is not None:
            try:
                self._mic_stream.stop()
                self._mic_stream.close()
            except Exception:  # noqa: BLE001
                pass
            self._mic_stream = None
        if self._tap is not None:
            try:
                self._tap.terminate()
                self._tap.wait(timeout=3)
            except Exception:  # noqa: BLE001
                self._tap.kill()
            self._tap = None
        if self._tap_thread is not None:
            self._tap_thread.join(timeout=3)
            self._tap_thread = None

    def _watch_loop(self) -> None:
        """CoreAudio suit le périphérique par défaut tout seul : rien à surveiller."""
        return
