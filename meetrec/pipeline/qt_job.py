"""Tâche de traitement Qt (widget Windows) : exécute process_meeting dans un fil et émet la progression."""
from __future__ import annotations

import traceback

from PySide6.QtCore import QThread, Signal

from ..config import Settings
from ..store.db import Store
from .job import process_meeting


class ProcessingJob(QThread):
    progress = Signal(str)
    done = Signal(int, str)  # id de la réunion, message d'erreur (vide si tout va bien)

    def __init__(self, meeting_id: int, settings: Settings, store: Store, summary_only: bool = False, parent=None):
        super().__init__(parent)
        self.meeting_id = meeting_id
        self.settings = settings
        self.store = store
        self.summary_only = summary_only

    def run(self) -> None:
        try:
            if self.settings.server_url:  # mode serveur : la partie lourde se fait sur le serveur MeetRec
                from .remote_job import process_remote as process
            else:
                process = process_meeting
            warning = process(self.meeting_id, self.settings, self.store, self.progress.emit, self.summary_only)
            self.done.emit(self.meeting_id, warning)
        except Exception as exc:
            traceback.print_exc()
            self.store.update_meeting(self.meeting_id, status="error", error=str(exc))
            self.done.emit(self.meeting_id, str(exc))
