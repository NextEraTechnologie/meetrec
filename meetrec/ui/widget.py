"""Widget flottant : sans bordure, toujours au premier plan, déplaçable."""
from __future__ import annotations

from PySide6.QtCore import QPoint, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QPainter
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QProgressBar, QPushButton, QVBoxLayout, QWidget

from ..app import Controller
from ..platform.capture_exclusion import round_corners

STYLE = """
#root { background: #1e1f24; border: 1px solid #3a3c44; }
QLabel { color: #e8e8ea; }
#timer { font: 600 15px 'Segoe UI'; min-width: 66px; }
#status { color: #9a9ca6; font: 11px 'Segoe UI'; }
QPushButton { color: #e8e8ea; background: #2b2d34; border: none; border-radius: 6px;
              font: 14px 'Segoe UI Symbol'; min-width: 30px; min-height: 30px; }
QPushButton:hover { background: #3a3c46; }
QPushButton:disabled { color: #5c5e68; }
#rec { color: #ff5a5f; font-size: 16px; }
#rec[recording="true"] { background: #ff5a5f; color: white; }
#screen[on="true"] { background: #2f7d5b; }
#voices[off="false"] { background: #2f7d5b; }
#voices[off="true"] { background: #2b2d34; }
#mic[muted="true"] { background: #ff5a5f; color: white; }
QProgressBar { background: #2b2d34; border: none; border-radius: 6px; color: #e8e8ea;
               font: 600 10px 'Segoe UI'; text-align: center; }
QProgressBar::chunk { background: #5aa9ff; border-radius: 6px; }
QLineEdit { background: #2b2d34; color: #e8e8ea; border: 1px solid #3a3c44; border-radius: 6px;
            padding: 4px 6px; font: 12px 'Segoe UI'; }
"""


def fmt_time(seconds: float) -> str:
    s = int(seconds)
    return f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"


class LevelMeter(QWidget):
    """Deux barres : micro (haut) et son du PC (bas)."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setFixedSize(54, 22)
        self._values = [0.0, 0.0]
        self.setToolTip("Niveaux : micro (haut), son du PC (bas)")

    def set_levels(self, mic: float, system: float) -> None:
        # Montée immédiate, descente progressive
        for i, v in enumerate((mic, system)):
            self._values[i] = max(v, self._values[i] * 0.8)
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        for i, (value, color) in enumerate(zip(self._values, ("#4cc38a", "#5aa9ff"))):
            y = 3 + i * 10
            p.setBrush(QColor("#2b2d34"))
            p.drawRoundedRect(QRectF(0, y, self.width(), 6), 3, 3)
            # Échelle perceptive : une voix normale remplit environ la moitié
            w = self.width() * min(1.0, value ** 0.5)
            if w > 1:
                p.setBrush(QColor(color))
                p.drawRoundedRect(QRectF(0, y, w, 6), 3, 3)


class FloatingWidget(QWidget):
    open_history = Signal()
    open_settings = Signal()
    quit_requested = Signal()

    def __init__(self, controller: Controller):
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool,
        )
        self.controller = controller
        self._drag: QPoint | None = None
        self._pending_marker: int | None = None
        self.setAttribute(Qt.WidgetAttribute.WA_MacAlwaysShowToolWindow, True)  # macOS : ne disparaît pas quand une autre application passe devant
        self.setObjectName("root")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(STYLE)
        self.setWindowTitle("MeetRec")

        self.rec_btn = QPushButton("●", objectName="rec")
        self.rec_btn.setToolTip("Démarrer / arrêter l'enregistrement")
        self.pause_btn = QPushButton("❚❚")
        self.pause_btn.setToolTip("Pause / reprise")
        self.timer_lbl = QLabel("00:00:00", objectName="timer")
        self.meter = LevelMeter()
        self.mic_btn = QPushButton("🎤", objectName="mic")
        self.mic_btn.setToolTip("Couper le micro (seul le son du PC est enregistré)")
        self.screen_btn = QPushButton("👁", objectName="screen")
        self.screen_btn.setToolTip("Capturer l'écran pendant la réunion (diapositives, tableaux partagés) "
                                   "pour enrichir le compte rendu")
        self.voices_btn = QPushButton("👥", objectName="voices")
        self._voices_on: bool | None = None
        self.progress = QProgressBar()
        self.progress.setFixedHeight(14)
        self.progress.setRange(0, 100)
        self.progress.setFormat("Traitement %p %")
        self.progress.hide()
        self.marker_btn = QPushButton("⚑")
        self.marker_btn.setToolTip("Poser un marqueur et saisir une note")
        self.history_btn = QPushButton("☰")
        self.history_btn.setToolTip("Historique des réunions")
        self.settings_btn = QPushButton("⚙")
        self.settings_btn.setToolTip("Réglages")
        self.hide_btn = QPushButton("–")
        self.hide_btn.setToolTip("Masquer (l'icône reste dans la zone de notification)")

        row = QHBoxLayout()
        row.setSpacing(6)
        for w in (self.rec_btn, self.pause_btn, self.mic_btn, self.screen_btn, self.voices_btn, self.timer_lbl, self.meter, self.marker_btn,
                  self.history_btn, self.settings_btn, self.hide_btn):
            row.addWidget(w)

        self.note_edit = QLineEdit()
        self.note_edit.setPlaceholderText("Note pour ce marqueur, puis Entrée")
        self.note_edit.hide()
        self.status_lbl = QLabel("Prêt", objectName="status")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 6)
        layout.setSpacing(5)
        layout.addLayout(row)
        layout.addWidget(self.note_edit)
        layout.addWidget(self.progress)
        layout.addWidget(self.status_lbl)

        self.mic_btn.clicked.connect(controller.toggle_mic)
        self.voices_btn.clicked.connect(self._toggle_voices)
        self.screen_btn.clicked.connect(controller.toggle_screens)
        controller.screens_changed.connect(self._on_screens)
        controller.mic_muted_changed.connect(self._on_mic_muted)
        controller.processing_percent.connect(self._on_percent)
        self.rec_btn.clicked.connect(controller.toggle)
        self.pause_btn.clicked.connect(controller.pause_toggle)
        self.marker_btn.clicked.connect(self._marker_with_note)
        self.note_edit.returnPressed.connect(self._save_note)
        self.history_btn.clicked.connect(self.open_history)
        self.settings_btn.clicked.connect(self.open_settings)
        self.hide_btn.clicked.connect(self.hide)
        controller.state_changed.connect(self._on_state)
        controller.message.connect(self.status_lbl.setText)
        controller.marker_added.connect(self._on_marker)

        self._tick = QTimer(self, interval=80)
        self._tick.timeout.connect(self._refresh)
        self._tick.start()
        self._on_state(controller.state)
        self.adjustSize()

    # --- placement ---
    def place(self, x: int, y: int) -> None:
        screen = QGuiApplication.primaryScreen().availableGeometry()
        if x < 0 or y < 0 or not any(s.availableGeometry().contains(QPoint(x, y)) for s in QGuiApplication.screens()):
            x = screen.right() - self.sizeHint().width() - 24
            y = screen.top() + 24
        self.move(x, y)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        round_corners(self)

    def toggle_visible(self) -> None:
        self.setVisible(not self.isVisible())

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag = event.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag)

    def mouseReleaseEvent(self, _event) -> None:  # noqa: N802
        if self._drag is not None:
            self._drag = None
            s = self.controller.settings
            s.widget_x, s.widget_y = self.x(), self.y()
            s.save()

    def _on_mic_muted(self, muted: bool) -> None:
        self.mic_btn.setProperty("muted", "true" if muted else "false")
        self.mic_btn.setText("🔇" if muted else "🎤")
        self.mic_btn.setToolTip("Micro coupé : seul le son du PC est enregistré (cliquer pour rétablir)" if muted
                                else "Couper le micro (seul le son du PC est enregistré)")
        self.mic_btn.style().unpolish(self.mic_btn)
        self.mic_btn.style().polish(self.mic_btn)

    def _on_screens(self, enabled: bool, count: int) -> None:
        self.screen_btn.setProperty("on", "true" if enabled else "false")
        self.screen_btn.setToolTip(
            f"Captures d'écran activées ({count} dans cette réunion). Cliquer pour couper." if enabled
            else "Capturer l'écran pendant la réunion (diapositives, tableaux partagés) pour enrichir le compte rendu")
        self.screen_btn.style().unpolish(self.screen_btn)
        self.screen_btn.style().polish(self.screen_btn)

    def _toggle_voices(self) -> None:
        s = self.controller.settings
        s.diarize = not s.diarize
        s.save()
        self._show_voices()

    def _show_voices(self) -> None:
        on = self.controller.settings.diarize
        if on == self._voices_on:
            return
        self._voices_on = on
        self.voices_btn.setProperty("off", "false" if on else "true")
        self.voices_btn.setText("👥" if on else "🚫")
        self.voices_btn.setToolTip(
            "Analyse des voix activée : sépare les locuteurs après la réunion (plus long). Cliquer pour désactiver."
            if on else "Analyse des voix désactivée : traitement plus rapide, un seul locuteur par piste. Cliquer pour activer.")
        self.voices_btn.style().unpolish(self.voices_btn)
        self.voices_btn.style().polish(self.voices_btn)

    def _on_percent(self, percent: int) -> None:
        self.progress.setVisible(percent >= 0)
        if percent >= 0:
            self.progress.setValue(percent)
        self.adjustSize()

    # --- état ---
    def _on_state(self, state: str) -> None:
        active = state != "idle"
        self.rec_btn.setText("■" if active else "●")
        self.rec_btn.setProperty("recording", "true" if state == "recording" else "false")
        self.rec_btn.style().unpolish(self.rec_btn)
        self.rec_btn.style().polish(self.rec_btn)
        self.pause_btn.setEnabled(active)
        self.pause_btn.setText("▶" if state == "paused" else "❚❚")
        self.marker_btn.setEnabled(active)
        if not active:
            self._hide_note()

    def _refresh(self) -> None:
        self._show_voices()  # suit aussi la case des Réglages
        rec = self.controller.recorder
        if rec.state != "idle":
            self.timer_lbl.setText(fmt_time(rec.elapsed()))
            self.meter.set_levels(*rec.levels())
        else:
            self.meter.set_levels(0.0, 0.0)

    # --- marqueurs ---
    def _on_marker(self, _marker_id: int, t: float) -> None:
        self.status_lbl.setText(f"Marqueur posé à {fmt_time(t)}")

    def _marker_with_note(self) -> None:
        marker_id = self.controller.add_marker()
        if marker_id is None:
            return
        self._pending_marker = marker_id
        self.note_edit.clear()
        self.note_edit.show()
        self.adjustSize()
        self.activateWindow()
        self.note_edit.setFocus()

    def _save_note(self) -> None:
        text = self.note_edit.text().strip()
        if self._pending_marker is not None and text:
            self.controller.store.set_marker_text(self._pending_marker, text)
            self.status_lbl.setText("Note enregistrée")
        self._hide_note()

    def _hide_note(self) -> None:
        self._pending_marker = None
        if self.note_edit.isVisible():
            self.note_edit.hide()
            self.adjustSize()

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape and self.note_edit.isVisible():
            self._hide_note()
        else:
            super().keyPressEvent(event)
