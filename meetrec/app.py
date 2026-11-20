"""Contrôleur : relie l'enregistreur, la base et la file de traitement."""
from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from . import context
from .audio.recorder import make_recorder, recorded_duration
from .config import VOICES_DB, Settings
from .pipeline.merge import is_default_name
from .screen import ScreenWatcher
from .store.db import Store
from .store.voices import VoiceStore


class Controller(QObject):
    state_changed = Signal(str)          # idle | recording | paused
    message = Signal(str)                # texte court affiché dans le widget
    meeting_changed = Signal(int)        # une réunion a été créée ou mise à jour
    marker_added = Signal(int, float)    # id du marqueur, instant
    mic_muted_changed = Signal(bool)
    screens_changed = Signal(bool, int)  # capture d'écran activée ?, nombre de captures de la réunion
    processing_percent = Signal(int)     # avancement du traitement, 0 à 100 ; -1 = aucun traitement

    def __init__(self, settings: Settings, parent: QObject | None = None):
        super().__init__(parent)
        self.settings = settings
        self.store = Store(Path(settings.data_dir) / "meetrec.db")
        self.voices = VoiceStore(VOICES_DB)
        self.recorder = make_recorder()
        self.screens = ScreenWatcher(self.recorder.elapsed, lambda: self.recorder.state == "recording", self)
        self.screens.count_changed.connect(lambda n: self.screens_changed.emit(self.screens.enabled, n))
        self.meeting_id: int | None = None
        self._jobs: list[tuple[int, bool]] = []  # (id de la réunion, compte rendu seul)
        self._job = None
        self._running: int | None = None  # réunion en cours de traitement
        self._percent = 0

    # --- enregistrement ---
    @property
    def state(self) -> str:
        return self.recorder.state

    def toggle(self) -> None:
        if self.state == "idle":
            self.start()
        else:
            self.stop()

    def start(self) -> None:
        if self.state != "idle":
            return
        now = datetime.now()
        title = f"Réunion du {now:%d/%m/%Y à %H:%M}"
        folder = Path(self.settings.data_dir) / f"{now:%Y-%m-%d_%H%M%S}"
        try:
            self.recorder.start(folder, self.settings.mic_device)
        except Exception as exc:
            self.message.emit(f"Erreur audio : {exc}")
            return
        self.meeting_id = self.store.create_meeting(title, now.isoformat(timespec="seconds"), str(folder))
        labels = {"mic": "micro", "sys": "son du PC"}
        missing = [label for name, label in labels.items() if name not in self.recorder.sources]
        if missing:
            detail = getattr(self.recorder, "sys_error", "") if "son du PC" in missing else ""
            self.message.emit("Enregistrement sans " + " ni ".join(missing) + (f" — {detail}" if detail else ""))
        else:
            self.message.emit("Enregistrement en cours")
        self.screens.begin_meeting(folder)
        context.snapshot(folder)  # fenêtre de visio ouverte : titre de la réunion
        self.state_changed.emit(self.state)
        self.meeting_changed.emit(self.meeting_id)

    def toggle_screens(self) -> None:
        """Active ou coupe la capture de l'écran (pour que les diapositives et tableaux partagés servent de contexte)."""
        self.screens.set_enabled(not self.screens.enabled)
        self.screens_changed.emit(self.screens.enabled, self.screens.count)
        if self.state != "idle":
            self.message.emit("Captures d'écran activées" if self.screens.enabled else "Captures d'écran coupées")

    def toggle_mic(self) -> None:
        """Coupe ou rétablit le micro (utilisable avant comme pendant l'enregistrement)."""
        self.recorder.mic_muted = not self.recorder.mic_muted
        muted = self.recorder.mic_muted
        if self.state != "idle":
            self.message.emit("Micro coupé : seul le son du PC est enregistré" if muted else "Micro rétabli")
        self.mic_muted_changed.emit(muted)

    def pause_toggle(self) -> None:
        if self.state == "recording":
            self.recorder.pause()
            self.message.emit("En pause")
        elif self.state == "paused":
            self.recorder.resume()
            self.message.emit("Enregistrement en cours")
        else:
            return
        self.state_changed.emit(self.state)

    def add_marker(self, text: str = "") -> int | None:
        if self.meeting_id is None or self.state == "idle":
            return None
        t = self.recorder.elapsed()
        marker_id = self.store.add_marker(self.meeting_id, t, text)
        self.marker_added.emit(marker_id, t)
        return marker_id

    def stop(self) -> None:
        if self.state == "idle" or self.meeting_id is None:
            return
        meeting_id = self.meeting_id
        if self.screens.enabled:
            self.screens.capture()  # dernier état de l'écran
        self.screens.end_meeting()
        meeting = self.store.get_meeting(meeting_id)
        if meeting is not None:
            context.snapshot(Path(meeting["folder"]))
        duration = self.recorder.stop()
        self.meeting_id = None
        self.store.update_meeting(meeting_id, duration=duration, status="recorded")
        self.state_changed.emit(self.state)
        self.meeting_changed.emit(meeting_id)
        self.process(meeting_id)

    # --- locuteurs et voix ---
    def rename_speaker(self, meeting_id: int, key: str, name: str) -> bool:
        """Renomme un locuteur et mémorise sa voix sous ce nom. Renvoie True si la voix a été mémorisée."""
        name = name.strip()
        if not name:
            return False
        self.store.rename_speaker(meeting_id, key, name)
        meeting = self.store.get_meeting(meeting_id)
        if meeting is None or not self.settings.voice_recognition or is_default_name(name):
            return False
        voice = self.voices.meeting(meeting["folder"]).get(key)
        if voice is None:
            return False
        embedding, model, _recognized = voice
        self.voices.enroll(name, embedding, model, source=(meeting["folder"], key))
        return True

    def delete_meeting(self, meeting_id: int) -> None:
        meeting = self.store.get_meeting(meeting_id)
        if meeting is not None:
            self.voices.delete_meeting(meeting["folder"])
        self.store.delete_meeting(meeting_id)

    # --- traitement après réunion ---
    def process(self, meeting_id: int, summary_only: bool = False) -> None:
        if meeting_id == self._running or any(queued == meeting_id for queued, _only in self._jobs):
            return  # déjà en file d'attente ou en cours de traitement
        self._jobs.append((meeting_id, summary_only))
        self._next_job()

    @property
    def busy(self) -> bool:
        return self._job is not None

    def _next_job(self) -> None:
        if self._job is not None or not self._jobs:
            return
        from .pipeline.qt_job import ProcessingJob

        meeting_id, summary_only = self._jobs.pop(0)
        job = ProcessingJob(meeting_id, self.settings, self.store, summary_only=summary_only, parent=self)
        job.progress.connect(self._job_progress)
        job.done.connect(self._job_done)
        self._job = job
        self._running = meeting_id
        self._percent = 0
        self.processing_percent.emit(0)
        job.start()

    def _job_progress(self, text: str) -> None:
        from .pipeline.job import percent_of

        self._percent = percent_of(text, self._percent)
        self.processing_percent.emit(self._percent)
        self.message.emit(text)

    def _job_done(self, meeting_id: int, error: str) -> None:
        self._job = None
        self._running = None
        self.processing_percent.emit(-1 if not self._jobs else 0)
        meeting = self.store.get_meeting(meeting_id)
        if meeting is not None and meeting["status"] == "error":
            self.message.emit(f"Échec du traitement : {error}")
        elif error:
            self.message.emit(f"Transcription prête ; compte rendu impossible : {error}")
        else:
            self.message.emit("Compte rendu prêt")
        self.meeting_changed.emit(meeting_id)
        self._next_job()

    def recover_interrupted(self) -> int:
        """Reprend les réunions restées en cours après une fermeture forcée. Renvoie leur nombre."""
        # On relève d'abord les trois listes : changer un statut en cours de route ferait revenir
        # la même réunion dans la liste suivante
        found: list[tuple[str, object]] = []
        seen: set[int] = set()
        for status in ("recording", "recorded", "processing"):
            for m in self.store.meetings_with_status(status):
                if m["id"] not in seen:
                    seen.add(m["id"])
                    found.append((status, m))
        count = 0
        for status, m in found:
            folder = Path(m["folder"])
            if status == "recording":
                duration = recorded_duration(folder) if folder.exists() else 0.0
                if duration < 1.0:
                    self.store.update_meeting(m["id"], status="error", error="Enregistrement vide ou introuvable")
                    continue
                self.store.update_meeting(m["id"], duration=duration, status="recorded")
            self.process(m["id"])
            count += 1
        return count

    def shutdown(self) -> None:
        if self.state != "idle":
            self.stop()


def safe_filename(text: str) -> str:
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "-", text).strip(" .") or "reunion"
