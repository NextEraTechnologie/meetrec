"""Historique : liste des réunions, compte rendu, transcription, locuteurs, écoute, exports."""
from __future__ import annotations

import os
import shutil
from bisect import bisect_right
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QColor, QTextCursor, QTextFormat
from PySide6.QtWidgets import (
    QDialog, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox,
    QPushButton, QSlider, QSplitter, QTableWidget, QTableWidgetItem, QTabWidget, QTextBrowser, QTextEdit,
    QVBoxLayout, QWidget,
)

from ..app import Controller, safe_filename
from ..audio import AUDIO_FILE
from ..export import build_markdown, export_meeting
from ..export.document import speaking_time_lines, transcript_rows
from ..pipeline.merge import paragraphs, speaking_time
from ..platform.desktop import open_path
from ..pipeline.summarize.base import fmt_ts

STATUS = {
    "recording": "enregistrement en cours",
    "recorded": "en attente de traitement",
    "processing": "traitement en cours",
    "done": "",
    "error": "erreur",
}


class HistoryWindow(QWidget):
    def __init__(self, controller: Controller):
        super().__init__()
        self.controller = controller
        self.store = controller.store
        self.meeting_id: int | None = None
        self._loading = False
        self.setWindowTitle("Historique des réunions — MeetRec")
        self.resize(1000, 680)

        # Colonne de gauche : recherche + liste
        self.search = QLineEdit(placeholderText="Rechercher dans les titres, comptes rendus et transcriptions…")
        self.search.setClearButtonEnabled(True)
        self.list = QListWidget()
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        lv.addWidget(self.search)
        lv.addWidget(self.list)

        # Colonne de droite
        self.title = QLineEdit()
        self.title.setStyleSheet("font: 600 16px 'Segoe UI';")
        self.info = QLabel()
        self.info.setWordWrap(True)
        self.summary_view = QTextBrowser()
        self.transcript_view = QTextBrowser()
        self.speakers = QTableWidget(0, 4)
        self.speakers.setHorizontalHeaderLabels(["Locuteur détecté", "Nom affiché (modifiable)", "Temps de parole", "Voix"])
        self.speakers.horizontalHeader().setStretchLastSection(True)
        for column, width in enumerate((170, 210, 150)):
            self.speakers.setColumnWidth(column, width)
        self.voices_hint = QLabel(
            "Donnez son nom à un locuteur : MeetRec mémorise sa voix et le nommera tout seul dans les réunions suivantes."
        )
        self.voices_hint.setWordWrap(True)
        self.voices_btn = QPushButton("Voix mémorisées…")
        speakers_tab = QWidget()
        sv = QVBoxLayout(speakers_tab)
        sv.setContentsMargins(6, 6, 6, 6)
        hint_row = QHBoxLayout()
        hint_row.addWidget(self.voices_hint, 1)
        hint_row.addWidget(self.voices_btn)
        sv.addLayout(hint_row)
        sv.addWidget(self.speakers)
        self.tabs = QTabWidget()
        self.tabs.addTab(self.summary_view, "Compte rendu")
        self.tabs.addTab(self.transcript_view, "Transcription")
        self.tabs.addTab(speakers_tab, "Locuteurs")

        self.play_btn = QPushButton("▶ Écouter")
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.pos_lbl = QLabel("00:00")
        player_row = QHBoxLayout()
        player_row.addWidget(self.play_btn)
        player_row.addWidget(self.slider, 1)
        player_row.addWidget(self.pos_lbl)

        self.export_md_btn = QPushButton("Exporter en Markdown…")
        self.export_docx_btn = QPushButton("Exporter en Word…")
        self.folder_btn = QPushButton("Ouvrir le dossier")
        self.resummarize_btn = QPushButton("Refaire le compte rendu")
        self.retranscribe_btn = QPushButton("Retranscrire")
        self.delete_btn = QPushButton("Supprimer")
        actions = QHBoxLayout()
        for b in (self.export_md_btn, self.export_docx_btn, self.folder_btn):
            actions.addWidget(b)
        actions.addStretch()
        for b in (self.resummarize_btn, self.retranscribe_btn, self.delete_btn):
            actions.addWidget(b)
        self.resummarize_btn.setToolTip("Régénère le compte rendu avec le moteur choisi dans les réglages")
        self.retranscribe_btn.setToolTip("Relance la transcription avec le moteur choisi dans les réglages")

        right = QWidget()
        rv = QVBoxLayout(right)
        rv.setContentsMargins(0, 0, 0, 0)
        rv.addWidget(self.title)
        rv.addWidget(self.info)
        rv.addWidget(self.tabs, 1)
        rv.addLayout(player_row)
        rv.addLayout(actions)
        self.detail = right

        splitter = QSplitter()
        splitter.addWidget(left)
        splitter.addWidget(right)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([300, 700])
        layout = QVBoxLayout(self)
        layout.addWidget(splitter)

        # Lecture audio (QtMultimedia chargé ici pour ne pas ralentir le démarrage du widget)
        from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer

        self.player = QMediaPlayer(self)
        self.audio_out = QAudioOutput(self)
        self.player.setAudioOutput(self.audio_out)
        self._playing_state = QMediaPlayer.PlaybackState.PlayingState
        self._stopped_state = QMediaPlayer.PlaybackState.StoppedState
        self._starts: list[int] = []
        self._current_block = -1
        self.player.positionChanged.connect(self._on_position)
        self.player.durationChanged.connect(lambda d: self.slider.setRange(0, d))
        self.player.playbackStateChanged.connect(
            lambda s: self.play_btn.setText("❚❚ Pause" if s == self._playing_state else "▶ Écouter")
        )
        self.slider.sliderMoved.connect(self.player.setPosition)
        self.play_btn.clicked.connect(self._toggle_play)

        self.search.textChanged.connect(self.refresh)
        self.list.currentItemChanged.connect(self._on_select)
        self.title.editingFinished.connect(self._rename)
        self.speakers.itemChanged.connect(self._speaker_renamed)
        self.voices_btn.clicked.connect(self._show_voices)
        self.transcript_view.setOpenLinks(False)
        self.transcript_view.anchorClicked.connect(self._seek_link)
        self.export_md_btn.clicked.connect(lambda: self._export("md"))
        self.export_docx_btn.clicked.connect(lambda: self._export("docx"))
        self.folder_btn.clicked.connect(self._open_folder)
        self.resummarize_btn.clicked.connect(lambda: self._reprocess(summary_only=True))
        self.retranscribe_btn.clicked.connect(lambda: self._reprocess(summary_only=False))
        self.delete_btn.clicked.connect(self._delete)
        controller.meeting_changed.connect(self._on_meeting_changed)
        self.refresh()

    # --- liste ---
    def refresh(self, *_args) -> None:
        current = self.meeting_id
        self._loading = True
        self.list.clear()
        for m in self.store.list_meetings(self.search.text()):
            started = datetime.fromisoformat(m["started_at"])
            status = STATUS.get(m["status"], m["status"])
            sub = f"{started:%d/%m/%Y %H:%M} · {fmt_ts(m['duration'])}" + (f" · {status}" if status else "")
            item = QListWidgetItem(f"{m['title']}\n{sub}")
            item.setData(Qt.ItemDataRole.UserRole, m["id"])
            self.list.addItem(item)
            if m["id"] == current:
                self.list.setCurrentItem(item)
        self._loading = False
        if self.list.currentItem() is None and self.list.count():
            self.list.setCurrentRow(0)
        elif self.list.count() == 0:
            self.meeting_id = None
            self._show(None)

    def _on_select(self, item: QListWidgetItem | None, _previous=None) -> None:
        if self._loading:
            return
        meeting_id = item.data(Qt.ItemDataRole.UserRole) if item else None
        if meeting_id != self.meeting_id:
            self.player.stop()
        self.meeting_id = meeting_id
        self._show(meeting_id)

    def _on_meeting_changed(self, meeting_id: int) -> None:
        if self.isVisible():
            self.refresh()
            if meeting_id == self.meeting_id:
                self._show(meeting_id)

    # --- détail ---
    def _show(self, meeting_id: int | None) -> None:
        m = self.store.get_meeting(meeting_id) if meeting_id is not None else None
        self.detail.setEnabled(m is not None)
        if m is None:
            self.title.clear()
            self.info.setText("Aucune réunion.")
            self.summary_view.clear()
            self.transcript_view.clear()
            self.speakers.setRowCount(0)
            return
        self._loading = True
        self.title.setText(m["title"])
        started = datetime.fromisoformat(m["started_at"])
        info = f"{started:%d/%m/%Y à %H:%M} · durée {fmt_ts(m['duration'])}"
        if m["engine"]:
            info += f" · {m['engine']}"
        status = STATUS.get(m["status"], "")
        if status:
            info += f" · {status}"
        if m["error"]:
            info += f"\n⚠ {m['error']}"
        self.info.setText(info)

        markers = self.store.list_markers(meeting_id)
        rows = transcript_rows(self.store, meeting_id)
        summary = m["summary_md"].strip() or "*Pas encore de compte rendu.*"
        talk = speaking_time_lines(rows)
        if talk:
            summary += "\n\n" + "\n".join(talk)
        if markers:
            summary += "\n\n## Notes et marqueurs\n\n" + "\n".join(
                f"- **[{fmt_ts(k['t'])}]** {k['text'] or 'Marqueur'}" for k in markers
            )
        self.summary_view.setMarkdown(summary)

        html = []
        self._starts = []
        text_color = self.transcript_view.palette().text().color().name()
        for p in paragraphs(rows):
            self._starts.append(int(p["start"] * 1000))
            # toute la phrase est cliquable : un clic lance l'écoute à cet endroit
            html.append(
                f"<p><a href='t:{self._starts[-1]}' style='color:{text_color};text-decoration:none'>"
                f"<span style='color:#5aa9ff'>[{fmt_ts(p['start'])}]</span> <b>{_esc(p['speaker'])} :</b> "
                f"{_esc(p['text'])}</a></p>"
            )
        self.transcript_view.setHtml("".join(html) or "<p><i>Pas encore de transcription.</i></p>")
        self._current_block = -1
        self.transcript_view.setExtraSelections([])

        speakers = self.store.speakers(meeting_id)
        voices = self.controller.voices.meeting(m["folder"])
        known = {p.name.casefold() for p in self.controller.voices.profiles()}
        stats = {s["speaker"]: s for s in speaking_time(rows)}
        self.speakers.setRowCount(len(speakers))
        for row, (key, name) in enumerate(speakers.items()):
            label = _readonly(("Micro" if key.startswith("mic") else "Son du PC") + f" · voix {int(key.split(':')[1]) + 1}")
            label.setData(Qt.ItemDataRole.UserRole, key)
            self.speakers.setItem(row, 0, label)
            self.speakers.setItem(row, 1, QTableWidgetItem(name))
            s = stats.get(name)
            self.speakers.setItem(row, 2, _readonly(f"{fmt_ts(s['seconds'])} ({s['share']:.0%})" if s else "—"))
            if key not in voices:
                status = "pas d'empreinte"
            elif voices[key][2] and voices[key][2].casefold() == name.casefold():
                status = "reconnue automatiquement"
            elif name.casefold() in known:
                status = "mémorisée"
            else:
                status = "inconnue : donnez-lui un nom"
            self.speakers.setItem(row, 3, _readonly(status))

        audio = Path(m["folder"]) / AUDIO_FILE
        has_audio = audio.exists()
        self.play_btn.setEnabled(has_audio)
        self.slider.setEnabled(has_audio)
        if has_audio and self.player.source() != QUrl.fromLocalFile(str(audio)):
            self.player.setSource(QUrl.fromLocalFile(str(audio)))
        busy = m["status"] in ("recording", "recorded", "processing")
        has_text = bool(speakers)
        # pas de renommage pendant l'enregistrement ou le traitement : le traitement réécrit les locuteurs
        self.speakers.setEditTriggers(
            QTableWidget.EditTrigger.NoEditTriggers if busy else QTableWidget.EditTrigger.DoubleClicked
            | QTableWidget.EditTrigger.EditKeyPressed | QTableWidget.EditTrigger.AnyKeyPressed
        )
        for b in (self.export_md_btn, self.export_docx_btn):
            b.setEnabled(not busy)
        self.resummarize_btn.setEnabled(not busy and has_text)
        self.retranscribe_btn.setEnabled(not busy and has_audio)
        self.delete_btn.setEnabled(m["status"] != "recording" and m["status"] != "processing")
        self._loading = False

    def _rename(self) -> None:
        if self._loading or self.meeting_id is None:
            return
        title = self.title.text().strip()
        m = self.store.get_meeting(self.meeting_id)
        if title and m is not None and title != m["title"]:
            self.store.update_meeting(self.meeting_id, title=title)
            self.refresh()

    def _speaker_renamed(self, item: QTableWidgetItem) -> None:
        if self._loading or self.meeting_id is None or item.column() != 1:
            return
        key = self.speakers.item(item.row(), 0).data(Qt.ItemDataRole.UserRole)
        name = item.text().strip()
        if name:
            memorized = self.controller.rename_speaker(self.meeting_id, key, name)
            self._refresh_exports()
            self._show(self.meeting_id)
            if memorized:
                self.voices_hint.setText(f"Voix de « {name} » mémorisée : elle sera reconnue dans les prochaines réunions.")

    def _show_voices(self) -> None:
        VoicesDialog(self.controller, self).exec()
        if self.meeting_id is not None:
            self._show(self.meeting_id)

    def _refresh_exports(self) -> None:
        """Régénère les exports automatiques après un renommage."""
        m = self.store.get_meeting(self.meeting_id)
        s = self.controller.settings
        if m is not None and m["status"] == "done":
            try:
                export_meeting(self.store, self.meeting_id, Path(m["folder"]), md=s.export_md, docx=s.export_docx)
            except OSError:
                pass  # fichier ouvert dans Word : l'export manuel reste possible

    # --- lecture ---
    def _toggle_play(self) -> None:
        if self.player.playbackState() == self._playing_state:
            self.player.pause()
        else:
            self.player.play()

    def _on_position(self, ms: int) -> None:
        if not self.slider.isSliderDown():
            self.slider.setValue(ms)
        self.pos_lbl.setText(fmt_ts(ms / 1000))
        self._highlight(ms)

    def _highlight(self, ms: int) -> None:
        """Surligne dans la transcription la phrase en cours d'écoute."""
        if not self._starts or self.player.playbackState() == self._stopped_state:
            return
        index = max(0, bisect_right(self._starts, ms) - 1)
        if index == self._current_block:
            return
        self._current_block = index
        block = self.transcript_view.document().findBlockByNumber(index)
        if not block.isValid():
            return
        selection = QTextEdit.ExtraSelection()
        selection.cursor = QTextCursor(block)
        selection.cursor.select(QTextCursor.SelectionType.BlockUnderCursor)
        selection.format.setBackground(QColor(90, 169, 255, 60))
        selection.format.setProperty(QTextFormat.Property.FullWidthSelection, True)
        self.transcript_view.setExtraSelections([selection])
        if self.player.playbackState() == self._playing_state:
            self.transcript_view.setTextCursor(QTextCursor(block))
            self.transcript_view.ensureCursorVisible()

    def _seek_link(self, url: QUrl) -> None:
        text = url.toString()
        if text.startswith("t:") and self.play_btn.isEnabled():
            self.player.setPosition(int(text[2:]))
            self.player.play()

    # --- actions ---
    def _export(self, kind: str) -> None:
        if self.meeting_id is None:
            return
        m = self.store.get_meeting(self.meeting_id)
        default = str(Path(m["folder"]) / f"{safe_filename(m['title'])}.{kind}")
        filt = "Markdown (*.md)" if kind == "md" else "Word (*.docx)"
        path, _ = QFileDialog.getSaveFileName(self, "Exporter le compte rendu", default, filt)
        if not path:
            return
        try:
            if kind == "md":
                Path(path).write_text(build_markdown(self.store, self.meeting_id), encoding="utf-8")
            else:
                from ..export import write_docx

                write_docx(build_markdown(self.store, self.meeting_id), Path(path))
        except OSError as exc:
            QMessageBox.warning(self, "Export", f"Impossible d'écrire le fichier : {exc}")

    def _open_folder(self) -> None:
        m = self.store.get_meeting(self.meeting_id) if self.meeting_id is not None else None
        if m is not None and Path(m["folder"]).exists():
            open_path(m["folder"])

    def _reprocess(self, summary_only: bool) -> None:
        if self.meeting_id is None:
            return
        self.store.update_meeting(self.meeting_id, status="recorded")
        self.controller.process(self.meeting_id, summary_only=summary_only)
        self.refresh()
        self._show(self.meeting_id)

    def _delete(self) -> None:
        if self.meeting_id is None:
            return
        m = self.store.get_meeting(self.meeting_id)
        answer = QMessageBox.question(
            self, "Supprimer la réunion",
            f"Supprimer définitivement « {m['title']} » ?\n\nL'enregistrement audio, la transcription et les exports "
            f"du dossier suivant seront effacés :\n{m['folder']}",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.player.stop()
        self.player.setSource(QUrl())
        folder = Path(m["folder"])
        data_dir = Path(self.controller.settings.data_dir).resolve()
        # Garde-fou : on n'efface qu'un sous-dossier direct du dossier des réunions
        if folder.exists() and folder.resolve().parent == data_dir:
            shutil.rmtree(folder, ignore_errors=True)
        self.controller.delete_meeting(self.meeting_id)
        self.meeting_id = None
        self.refresh()

    def closeEvent(self, event) -> None:  # noqa: N802
        self.player.pause()
        super().closeEvent(event)


def _readonly(text: str) -> QTableWidgetItem:
    item = QTableWidgetItem(text)
    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
    return item


class VoicesDialog(QDialog):
    """Liste des voix mémorisées, avec suppression (données biométriques : l'utilisateur garde la main)."""

    def __init__(self, controller: Controller, parent: QWidget | None = None):
        super().__init__(parent)
        self.controller = controller
        self.setWindowTitle("Voix mémorisées — MeetRec")
        self.resize(520, 360)
        info = QLabel(
            "Empreintes vocales utilisées pour nommer automatiquement les locuteurs. Elles sont stockées "
            "uniquement sur ce PC (%APPDATA%\\MeetRec\\voices.db), jamais dans le dossier des réunions."
        )
        info.setWordWrap(True)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Nom", "Réunions utilisées", "Dernière mise à jour"])
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setColumnWidth(0, 200)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        delete = QPushButton("Supprimer la voix sélectionnée")
        delete_all = QPushButton("Tout supprimer")
        close = QPushButton("Fermer")
        row = QHBoxLayout()
        row.addWidget(delete)
        row.addWidget(delete_all)
        row.addStretch()
        row.addWidget(close)
        layout = QVBoxLayout(self)
        layout.addWidget(info)
        layout.addWidget(self.table, 1)
        layout.addLayout(row)
        delete.clicked.connect(self._delete)
        delete_all.clicked.connect(self._delete_all)
        close.clicked.connect(self.accept)
        self._fill()

    def _fill(self) -> None:
        profiles = self.controller.voices.profiles()
        self.table.setRowCount(len(profiles))
        for row, p in enumerate(profiles):
            name = _readonly(p.name)
            name.setData(Qt.ItemDataRole.UserRole, p.id)
            self.table.setItem(row, 0, name)
            self.table.setItem(row, 1, _readonly(str(p.samples)))
            self.table.setItem(row, 2, _readonly(p.updated_at.replace("T", " ")))

    def _delete(self) -> None:
        item = self.table.item(self.table.currentRow(), 0) if self.table.currentRow() >= 0 else None
        if item is None:
            return
        answer = QMessageBox.question(self, "Supprimer une voix", f"Oublier la voix de « {item.text()} » ?")
        if answer == QMessageBox.StandardButton.Yes:
            self.controller.voices.delete_profile(item.data(Qt.ItemDataRole.UserRole))
            self._fill()

    def _delete_all(self) -> None:
        answer = QMessageBox.question(
            self, "Tout supprimer",
            "Effacer toutes les empreintes vocales ?\n\nLes voix mémorisées et les empreintes de chaque réunion "
            "seront supprimées. Les réunions, transcriptions et noms déjà attribués sont conservés.",
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.controller.voices.delete_all()
            self._fill()


def _esc(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
