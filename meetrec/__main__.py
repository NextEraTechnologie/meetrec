"""Point d'entrée : python -m meetrec"""
from __future__ import annotations

import sys

from PySide6.QtCore import QLockFile
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QMenu, QMessageBox, QSystemTrayIcon

from . import APP_NAME
from .app import Controller
from .config import CONFIG_DIR, Settings
from .platform.capture_exclusion import CaptureExclusionFilter
from .platform.hotkeys import HotkeyManager
from .platform.share_detect import ShareWatcher
from .ui.settings import SettingsDialog
from .ui.widget import FloatingWidget


def make_icon(color: str) -> QIcon:
    pix = QPixmap(64, 64)
    pix.fill(QColor(0, 0, 0, 0))
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(QColor(0, 0, 0, 0))
    p.setBrush(QColor("#1e1f24"))
    p.drawEllipse(2, 2, 60, 60)
    p.setBrush(QColor(color))
    p.drawEllipse(18, 18, 28, 28)
    p.end()
    return QIcon(pix)


class MeetRecApp:
    def __init__(self, app: QApplication):
        self.app = app
        self.settings = Settings.load()
        self.exclusion = CaptureExclusionFilter(self.settings.hide_from_capture)
        app.installEventFilter(self.exclusion)

        self.controller = Controller(self.settings)
        self.widget = FloatingWidget(self.controller)
        self.widget.place(self.settings.widget_x, self.settings.widget_y)
        self.history = None

        self.hotkeys = HotkeyManager()
        app.installNativeEventFilter(self.hotkeys)

        self.icon_idle, self.icon_rec, self.icon_pause = make_icon("#9a9ca6"), make_icon("#ff5a5f"), make_icon("#f0ad4e")
        app.setWindowIcon(self.icon_idle)
        self.tray = QSystemTrayIcon(self.icon_idle)
        self.tray.setToolTip(APP_NAME)
        menu = QMenu()
        self.act_toggle = QAction("Démarrer l'enregistrement")
        self.act_toggle.triggered.connect(self.controller.toggle)
        act_show = QAction("Afficher / masquer le widget")
        act_show.triggered.connect(self.widget.toggle_visible)
        act_history = QAction("Historique des réunions")
        act_history.triggered.connect(self.show_history)
        act_settings = QAction("Réglages")
        act_settings.triggered.connect(self.show_settings)
        act_quit = QAction("Quitter")
        act_quit.triggered.connect(self.quit)
        self._actions = [self.act_toggle, act_show, act_history, act_settings, act_quit]
        for a in self._actions[:4]:
            menu.addAction(a)
        menu.addSeparator()
        menu.addAction(act_quit)
        self._menu = menu
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._tray_activated)
        self.tray.show()

        self.widget.open_history.connect(self.show_history)
        self.widget.open_settings.connect(self.show_settings)
        self.controller.state_changed.connect(self._on_state)

        # Partage d'écran en cours : les fenêtres de MeetRec disparaissent le temps du partage
        self._hidden_for_share: list = []
        self.share = ShareWatcher(parent=app)
        self.share.sharing_changed.connect(self._on_sharing)
        if self.settings.hide_when_sharing:
            self.share.start()

        self.register_hotkeys()
        self.widget.show()
        recovered = self.controller.recover_interrupted()
        if recovered:
            self.controller.message.emit(f"Reprise de {recovered} réunion(s) interrompue(s)")

    def register_hotkeys(self) -> None:
        self.hotkeys.unregister_all()
        c, s = self.controller, self.settings
        failed = []
        for text, callback in (
            (s.hotkey_toggle, c.toggle),
            (s.hotkey_pause, c.pause_toggle),
            (s.hotkey_marker, c.add_marker),
            (s.hotkey_hide, self.widget.toggle_visible),
        ):
            if text and not self.hotkeys.register(text, callback):
                failed.append(text)
        if failed:
            self.controller.message.emit("Raccourci indisponible : " + ", ".join(failed))

    def _on_sharing(self, sharing: bool) -> None:
        if sharing:
            self._hidden_for_share = [w for w in self.app.topLevelWidgets() if w.isWindow() and w.isVisible()]
            for w in self._hidden_for_share:
                w.hide()
            self.tray.setToolTip(f"{APP_NAME} — masqué pendant le partage d'écran")
        else:
            for w in self._hidden_for_share:
                w.show()
            self._hidden_for_share = []
            self.tray.setToolTip(APP_NAME)

    def _on_state(self, state: str) -> None:
        icon = {"recording": self.icon_rec, "paused": self.icon_pause}.get(state, self.icon_idle)
        self.tray.setIcon(icon)
        self.act_toggle.setText("Démarrer l'enregistrement" if state == "idle" else "Arrêter l'enregistrement")

    def _tray_activated(self, reason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.widget.toggle_visible()

    def show_history(self) -> None:
        from .ui.history import HistoryWindow

        if self.history is None:
            self.history = HistoryWindow(self.controller)
        self.history.refresh()
        self.history.show()
        self.history.raise_()
        self.history.activateWindow()

    def show_settings(self) -> None:
        dialog = SettingsDialog(self.settings)
        if dialog.exec():
            self.exclusion.set_enabled(self.settings.hide_from_capture)
            if self.settings.hide_when_sharing:
                self.share.start()
            else:
                self.share.stop()
                if self.share.sharing:
                    self._on_sharing(False)
                    self.share.sharing = False
            self.register_hotkeys()
            if getattr(dialog, "data_dir_changed", False):
                QMessageBox.information(
                    None, APP_NAME, "Le nouveau dossier des réunions sera utilisé au prochain démarrage de l'application."
                )

    def quit(self) -> None:
        if self.controller.state != "idle":
            answer = QMessageBox.question(
                None, APP_NAME, "Un enregistrement est en cours. L'arrêter et quitter ?"
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        self.controller.shutdown()
        self.hotkeys.unregister_all()
        self.tray.hide()
        self.app.quit()


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setQuitOnLastWindowClosed(False)
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    lock = QLockFile(str(CONFIG_DIR / "app.lock"))
    if not lock.tryLock(100):
        QMessageBox.information(None, APP_NAME, "MeetRec est déjà lancé (icône dans la zone de notification).")
        return 0
    meetrec = MeetRecApp(app)  # noqa: F841 — garde les objets en vie
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
