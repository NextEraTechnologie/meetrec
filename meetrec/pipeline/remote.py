"""Analyse sur un worker GPU distant, démarré à la demande.

Le serveur (VPS léger, toujours allumé) envoie l'audio compressé au worker, suit sa progression et récupère
transcription et empreintes de voix. Un GPU « à la demande » (RunPod, Vast, un script maison…) est démarré par
`worker_wake_url` quand une réunion arrive, puis arrêté par `worker_stop_url` après `worker_idle_minutes` sans travail.
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import httpx

from ..audio import AUDIO_FILE
from ..config import SECRET_WORKER, SECRET_WORKER_HOOK, Settings, get_secret
from .analyze import Analysis, Report, analysis_from_json
from .transcribe.base import TranscriptionError

# Réglages transmis au worker pour une analyse (le reste vient de sa propre configuration)
SENT_SETTINGS = ["stt_engine", "whisper_model", "whisper_device", "languages", "darija_model", "cloud_base_url",
                 "cloud_model", "diarize", "voice_cluster_threshold", "voice_merge_threshold"]
START_TIMEOUT = 420.0  # un GPU à froid : démarrage de la machine + chargement des modèles

_stop_timer: threading.Timer | None = None
_stop_lock = threading.Lock()


def _headers(secret: str) -> dict:
    value = get_secret(secret)
    return {"Authorization": value if value.lower().startswith(("bearer ", "basic ")) else f"Bearer {value}"} if value else {}


def _healthy(url: str) -> bool:
    try:
        return httpx.get(f"{url}/health", timeout=5.0).status_code == 200
    except httpx.HTTPError:
        return False


def _call_hook(url: str) -> None:
    try:
        httpx.post(url, headers=_headers(SECRET_WORKER_HOOK), timeout=30.0).raise_for_status()
    except httpx.HTTPError as exc:
        raise TranscriptionError(f"Le démarrage/arrêt du GPU a échoué ({url}) : {exc}") from exc


def ensure_up(settings: Settings, report: Report, sleep=time.sleep, timeout: float = START_TIMEOUT) -> None:
    """Attend que le worker réponde, en le démarrant s'il est éteint et qu'une adresse de démarrage est fournie."""
    global _stop_timer
    with _stop_lock:
        if _stop_timer is not None:
            _stop_timer.cancel()  # du travail arrive : on ne l'éteint pas
            _stop_timer = None
    url = settings.worker_url.rstrip("/")
    if _healthy(url):
        return
    if not settings.worker_wake_url:
        raise TranscriptionError(f"Le worker GPU ne répond pas ({url}) et aucune adresse de démarrage n'est configurée.")
    report("Démarrage du GPU…")
    _call_hook(settings.worker_wake_url)
    started = time.monotonic()
    while time.monotonic() - started < timeout:
        sleep(3.0)
        if _healthy(url):
            return
        report(f"Démarrage du GPU… {int(time.monotonic() - started)} s")
    raise TranscriptionError(f"Le GPU n'a pas démarré en {int(timeout)} s.")


def schedule_stop(settings: Settings) -> None:
    """Éteint le worker après `worker_idle_minutes` sans nouveau travail (si une adresse d'arrêt est configurée)."""
    global _stop_timer
    if not settings.worker_stop_url:
        return
    with _stop_lock:
        if _stop_timer is not None:
            _stop_timer.cancel()

        def stop() -> None:
            try:
                _call_hook(settings.worker_stop_url)
            except TranscriptionError as exc:
                print(exc)

        _stop_timer = threading.Timer(max(1, settings.worker_idle_minutes) * 60.0, stop)
        _stop_timer.daemon = True
        _stop_timer.start()


class RemoteAnalyzer:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.url = settings.worker_url.rstrip("/")

    def analyze(self, folder: Path, report: Report) -> Analysis:
        audio = folder / AUDIO_FILE
        if not audio.exists():
            raise TranscriptionError(f"Audio introuvable : {audio}")
        headers = _headers(SECRET_WORKER)
        ensure_up(self.settings, report)
        job_id = ""
        try:
            report("Transfert de l'audio vers le GPU…")
            sent = {name: getattr(self.settings, name) for name in SENT_SETTINGS}
            with open(audio, "rb") as f:
                response = httpx.post(f"{self.url}/jobs", files={"audio": (AUDIO_FILE, f, "audio/ogg")},
                                      data={"settings": json.dumps(sent)}, headers=headers,
                                      timeout=httpx.Timeout(900.0, connect=15.0))
            if response.status_code == 401:
                raise TranscriptionError("Jeton du worker GPU refusé (Réglages → Worker GPU).")
            response.raise_for_status()
            job_id = response.json()["id"]
            return self._wait(job_id, headers, report)
        except httpx.HTTPError as exc:
            raise TranscriptionError(f"Échange avec le worker GPU impossible : {exc}") from exc
        finally:
            if job_id:
                try:
                    httpx.delete(f"{self.url}/jobs/{job_id}", headers=headers, timeout=10.0)
                except httpx.HTTPError:
                    pass
            schedule_stop(self.settings)

    def _wait(self, job_id: str, headers: dict, report: Report, sleep=time.sleep) -> Analysis:
        last, failures = "", 0
        while True:
            try:
                data = httpx.get(f"{self.url}/jobs/{job_id}", headers=headers, timeout=15.0).json()
                failures = 0
            except (httpx.HTTPError, ValueError):
                failures += 1
                if failures > 40:  # ~1 min sans réponse
                    raise TranscriptionError("Le worker GPU ne répond plus.")
                sleep(1.5)
                continue
            if data["state"] == "error":
                raise TranscriptionError(data.get("error") or "Échec de l'analyse sur le worker GPU.")
            if data["state"] == "done":
                return analysis_from_json(data["result"])
            if data.get("message") and data["message"] != last:
                last = data["message"]
                report(last)
            sleep(1.0)
