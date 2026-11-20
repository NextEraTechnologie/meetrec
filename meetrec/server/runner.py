"""File de traitement du serveur : une réunion à la fois (le GPU et le LLM ne se partagent pas bien)."""
from __future__ import annotations

import dataclasses
import queue
import threading
import traceback

from ..config import Settings
from ..pipeline.job import percent_of, process_meeting
from ..store.db import Store
from ..store.voices import VoiceStore

# Réglages qu'un client (widget, navigateur) peut modifier pour un seul traitement
OVERRIDABLE = {"diarize", "languages", "translate_english", "email_enabled", "correct_transcript", "screen_keep_images",
               "export_md", "export_docx", "stt_engine", "whisper_model"}


class JobRunner:
    def __init__(self, settings_provider, store: Store, voices: VoiceStore):
        self._settings = settings_provider      # () -> Settings : relu à chaque traitement (réglages modifiables en direct)
        self.store = store
        self.voices = voices
        self.progress: dict[int, dict] = {}
        self._queue: queue.Queue = queue.Queue()
        self._queued: set[int] = set()
        self._thread = threading.Thread(target=self._loop, name="meetrec-jobs", daemon=True)
        self._lock = threading.Lock()

    def start(self) -> None:
        self._thread.start()

    def enqueue(self, meeting_id: int, summary_only: bool = False, options: dict | None = None) -> bool:
        with self._lock:
            if meeting_id in self._queued:
                return False
            self._queued.add(meeting_id)
        clean = {k: v for k, v in (options or {}).items() if k in OVERRIDABLE}
        self.progress[meeting_id] = {"percent": 0, "message": "En attente"}
        self.store.update_meeting(meeting_id, status="recorded", error="")
        self._queue.put((meeting_id, summary_only, clean))
        return True

    def is_active(self, meeting_id: int) -> bool:
        return meeting_id in self._queued

    def _loop(self) -> None:
        while True:
            meeting_id, summary_only, options = self._queue.get()
            try:
                self._run(meeting_id, summary_only, options)
            finally:
                with self._lock:
                    self._queued.discard(meeting_id)
                self._queue.task_done()

    def _run(self, meeting_id: int, summary_only: bool, options: dict) -> None:
        state = self.progress.setdefault(meeting_id, {"percent": 0, "message": ""})

        def report(message: str) -> None:
            state["percent"] = percent_of(message, state["percent"])
            state["message"] = message

        try:
            settings: Settings = dataclasses.replace(self._settings(), **options)
            warning = process_meeting(meeting_id, settings, self.store, report, summary_only, self.voices)
            state.update(percent=100, message="Terminé" + (f" — {warning}" if warning else ""))
        except Exception as exc:  # noqa: BLE001 — l'échec d'une réunion ne doit pas arrêter la file
            traceback.print_exc()
            self.store.update_meeting(meeting_id, status="error", error=str(exc))
            state.update(message=f"Échec : {exc}")
