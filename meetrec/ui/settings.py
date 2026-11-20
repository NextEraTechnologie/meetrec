"""Fenêtre de réglages."""
from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QGroupBox,
    QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from .. import __version__
from ..config import (
    SECRET_ANTHROPIC, SECRET_CALENDAR, SECRET_CLOUD_STT, SECRET_GMAIL, SECRET_OPENAI, SECRET_SERVER, Settings, get_secret,
    set_secret,
)
from ..platform.hotkeys import parse_hotkey

HOTKEYS = [
    ("hotkey_toggle", "Démarrer / arrêter"),
    ("hotkey_pause", "Pause / reprise"),
    ("hotkey_marker", "Poser un marqueur"),
    ("hotkey_hide", "Masquer / afficher le widget"),
]


def _combo(items: list[tuple[str, str]], current: str) -> QComboBox:
    box = QComboBox()
    for value, label in items:
        box.addItem(label, value)
    idx = box.findData(current)
    box.setCurrentIndex(max(0, idx))
    return box


def _secret_edit(name: str) -> QLineEdit:
    edit = QLineEdit(get_secret(name))
    edit.setEchoMode(QLineEdit.EchoMode.Password)
    edit.setPlaceholderText("Stockée dans le Gestionnaire d'identifiants Windows")
    return edit


class SettingsDialog(QDialog):
    def __init__(self, settings: Settings, parent: QWidget | None = None):
        super().__init__(parent)
        self.settings = settings
        self.setWindowTitle(f"Réglages — MeetRec {__version__}")
        self.setMinimumWidth(520)
        s = settings

        # Général
        self.data_dir = QLineEdit(s.data_dir)
        browse = QPushButton("Parcourir…")
        browse.clicked.connect(self._browse)
        dir_row = QHBoxLayout()
        dir_row.addWidget(self.data_dir)
        dir_row.addWidget(browse)
        self.mic = QComboBox()
        self.mic.addItem("Micro par défaut de Windows", "")
        try:
            from ..audio.recorder import list_microphones

            for name in list_microphones():
                self.mic.addItem(name, name)
        except Exception:
            pass
        self.mic.setCurrentIndex(max(0, self.mic.findData(s.mic_device)))
        self.hide_capture = QCheckBox("Invisible dans les partages et captures d'écran")
        self.hide_capture.setChecked(s.hide_from_capture)
        self.hide_sharing = QCheckBox("Me masquer entièrement pendant un partage d'écran (Zoom, Teams, Meet…)")
        self.hide_sharing.setToolTip("Certains modes de partage signalent une fenêtre posée par-dessus le contenu partagé, "
                                     "même exclue de la capture. L'enregistrement continue ; l'icône de la zone de "
                                     "notification et les raccourcis restent actifs.")
        self.hide_sharing.setChecked(s.hide_when_sharing)
        general = QGroupBox("Général")
        form = QFormLayout(general)
        form.addRow("Dossier des réunions", dir_row)
        form.addRow("Micro", self.mic)
        form.addRow("", self.hide_capture)
        form.addRow("", self.hide_sharing)

        # Raccourcis
        self.hotkeys: dict[str, QLineEdit] = {}
        keys = QGroupBox("Raccourcis clavier globaux")
        form = QFormLayout(keys)
        for attr, label in HOTKEYS:
            edit = QLineEdit(getattr(s, attr))
            edit.setPlaceholderText("ex. Ctrl+Alt+R")
            self.hotkeys[attr] = edit
            form.addRow(label, edit)

        # Transcription
        self.stt_engine = _combo([("local", "Locale (Whisper sur ce PC)"), ("cloud", "API cloud")], s.stt_engine)
        self.whisper_model = _combo(
            [("large-v3-turbo", "large-v3-turbo (recommandé)"), ("large-v3", "large-v3 (plus lent, plus précis)"),
             ("medium", "medium"), ("small", "small (rapide)")],
            s.whisper_model,
        )
        self.whisper_device = _combo([("auto", "Automatique"), ("cuda", "GPU NVIDIA"), ("cpu", "Processeur")], s.whisper_device)
        self.languages = QLineEdit(s.languages)
        self.languages.setPlaceholderText("fr,en,ar")
        self.languages.setToolTip("Codes des langues parlées en réunion (ar = darija / arabe). "
                                  "Chaque passage est transcrit dans la plus vraisemblable de ces langues.")
        self.darija_model = QLineEdit(s.darija_model)
        self.darija_model.setPlaceholderText("Facultatif : dossier d'un modèle faster-whisper spécialisé darija")
        self.cloud_base_url = QLineEdit(s.cloud_base_url)
        self.cloud_model = QLineEdit(s.cloud_model)
        self.cloud_key = _secret_edit(SECRET_CLOUD_STT)
        self.diarize = QCheckBox("Analyser les voix pour séparer les locuteurs (allonge beaucoup le traitement)")
        self.diarize.setChecked(s.diarize)
        stt = QGroupBox("Transcription")
        form = QFormLayout(stt)
        form.addRow("Moteur", self.stt_engine)
        form.addRow("Modèle Whisper local", self.whisper_model)
        form.addRow("Calcul local", self.whisper_device)
        form.addRow("Langues parlées", self.languages)
        form.addRow("Modèle darija", self.darija_model)
        form.addRow("URL de l'API cloud", self.cloud_base_url)
        form.addRow("Modèle cloud", self.cloud_model)
        form.addRow("Clé API cloud", self.cloud_key)
        form.addRow("", self.diarize)

        # Compte rendu
        self.llm_engine = _combo(
            [("hermes", "ChatGPT via Hermes (abonnement déjà connecté)"), ("openai", "Fournisseur compatible OpenAI (clé API, OpenRouter, serveur perso…)"),
             ("claude", "Claude (API Anthropic)"),
             ("ollama", "Ollama (local)"), ("none", "Aucun (traduction locale, pas de compte rendu)")],
            s.llm_engine,
        )
        self.claude_model = QLineEdit(s.claude_model)
        self.anthropic_key = _secret_edit(SECRET_ANTHROPIC)
        self.openai_url = QLineEdit(s.openai_base_url)
        self.openai_model = QLineEdit(s.openai_model)
        self.openai_model.setPlaceholderText("ex. gpt-4.1, llama3.1:70b…")
        self.openai_key = _secret_edit(SECRET_OPENAI)
        self.fast_model = QLineEdit(s.llm_fast_model)
        self.fast_model.setPlaceholderText("Facultatif : modèle plus rapide pour traduction et correction")
        self.max_chars = QLineEdit(str(s.llm_max_prompt_chars))
        self.max_chars.setToolTip("Taille maximale d'une demande, en caractères. À baisser pour un petit modèle local.")
        self.ollama_url = QLineEdit(s.ollama_url)
        self.ollama_model = QLineEdit(s.ollama_model)
        self.translate_english = QCheckBox("Traduire aussi les passages en anglais (le darija l'est toujours)")
        self.translate_english.setChecked(s.translate_english)
        llm = QGroupBox("Compte rendu et traduction en français")
        form = QFormLayout(llm)
        form.addRow("Moteur", self.llm_engine)
        form.addRow("", self.translate_english)
        form.addRow("Adresse du fournisseur OpenAI", self.openai_url)
        form.addRow("Modèle du fournisseur", self.openai_model)
        form.addRow("Clé API du fournisseur", self.openai_key)
        form.addRow("Modèle rapide", self.fast_model)
        form.addRow("Taille max. d'une demande", self.max_chars)
        form.addRow("Clé API Anthropic", self.anthropic_key)
        form.addRow("Modèle Claude", self.claude_model)
        form.addRow("URL Ollama", self.ollama_url)
        form.addRow("Modèle Ollama", self.ollama_model)

        # Serveur MeetRec
        self.server_url = QLineEdit(s.server_url)
        self.server_url.setPlaceholderText("https://meetrec.mondomaine.fr — vide : traitement sur ce PC")
        self.server_token = _secret_edit(SECRET_SERVER)
        self.server_test = QPushButton("Tester la connexion")
        self.server_test.clicked.connect(self._test_server)
        server_box = QGroupBox("Serveur MeetRec (transcription sur GPU, accès web et téléphone)")
        form = QFormLayout(server_box)
        form.addRow("Adresse du serveur", self.server_url)
        form.addRow("Jeton d'accès", self.server_token)
        form.addRow("", self.server_test)

        # Contexte de la réunion
        self.correct = QCheckBox("Faire corriger les noms, sigles et chiffres de la transcription avant le compte rendu")
        self.correct.setToolTip("Utilise les participants du calendrier et le texte lu sur les captures d'écran. "
                                "Le texte d'origine est conservé ; seules des corrections proches du texte sont acceptées.")
        self.correct.setChecked(s.correct_transcript)
        self.calendar = _secret_edit(SECRET_CALENDAR)
        self.calendar.setPlaceholderText("Lien iCal secret (Google Agenda, Outlook) ou fichier .ics")
        self.calendar.setToolTip("Google Agenda : Paramètres → votre agenda → « Adresse secrète au format iCal ». "
                                 "Outlook : agenda publié (.ics). Le lien est stocké dans le Gestionnaire d'identifiants.")
        context_box = QGroupBox("Contexte de la réunion")
        form = QFormLayout(context_box)
        form.addRow("", self.correct)
        form.addRow("Calendrier (participants, titre)", self.calendar)

        # Exports
        self.export_md = QCheckBox("Markdown (.md)")
        self.export_md.setChecked(s.export_md)
        self.export_docx = QCheckBox("Word (.docx)")
        self.export_docx.setChecked(s.export_docx)
        self.keep_screens = QCheckBox("Garder les captures d'écran")
        self.keep_screens.setToolTip("Sinon elles sont supprimées une fois lues ; le texte lu reste dans ecran.md.")
        self.keep_screens.setChecked(s.screen_keep_images)
        exports = QGroupBox("Exports automatiques dans le dossier de la réunion")
        row = QHBoxLayout(exports)
        row.addWidget(self.export_md)
        row.addWidget(self.export_docx)
        row.addWidget(self.keep_screens)
        row.addStretch()

        # E-mail
        self.email_enabled = QCheckBox("Envoyer le compte rendu par e-mail à la fin du traitement")
        self.email_enabled.setChecked(s.email_enabled)
        self.email_address = QLineEdit(s.email_address)
        self.email_address.setPlaceholderText("votre.adresse@gmail.com (expéditeur et destinataire)")
        self.email_password = _secret_edit(SECRET_GMAIL)
        self.email_password.setToolTip("Mot de passe d'application Google (compte Google → Sécurité → "
                                       "Validation en deux étapes → Mots de passe des applications), pas le mot de passe du compte.")
        mail = QGroupBox("E-mail (Gmail)")
        form = QFormLayout(mail)
        form.addRow("", self.email_enabled)
        form.addRow("Adresse Gmail", self.email_address)
        form.addRow("Mot de passe d'application", self.email_password)

        self.backup_btn = QPushButton("Sauvegarder l'historique, la base et les voix…")
        self.backup_btn.clicked.connect(self._backup)

        self.error = QLabel("")
        self.error.setStyleSheet("color: #d9534f;")
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText("Enregistrer")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Annuler")
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)

        inner = QWidget()
        inner_layout = QVBoxLayout(inner)
        for box in (general, server_box, keys, stt, llm, context_box, exports, mail):
            inner_layout.addWidget(box)
        inner_layout.addWidget(self.backup_btn)
        scroll = QScrollArea()  # la fenêtre dépasse la hauteur d'un petit écran
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setWidget(inner)
        self.resize(max(560, inner.sizeHint().width() + 40), min(820, inner.sizeHint().height() + 120))
        layout = QVBoxLayout(self)
        layout.addWidget(scroll, 1)
        layout.addWidget(self.error)
        layout.addWidget(buttons)

    def _browse(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Dossier des réunions", self.data_dir.text())
        if path:
            self.data_dir.setText(path)

    def _test_server(self) -> None:
        import httpx
        from PySide6.QtWidgets import QMessageBox

        url = self.server_url.text().strip().rstrip("/")
        token = self.server_token.text().strip() or get_secret(SECRET_SERVER)
        try:
            health = httpx.get(f"{url}/api/health", timeout=8.0).json()
            auth = httpx.get(f"{url}/api/meetings", headers={"Authorization": f"Bearer {token}"}, timeout=8.0)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "Serveur", f"Connexion impossible : {exc}")
            return
        if auth.status_code == 401:
            QMessageBox.warning(self, "Serveur", "Le serveur répond, mais le jeton est refusé.")
        else:
            gpu = "worker GPU configuré" if health.get("worker") else "transcription sur le serveur lui-même"
            QMessageBox.information(self, "Serveur", f"Connecté (version {health.get('version', '?')}) — {gpu}.")

    def _backup(self) -> None:
        from pathlib import Path

        from PySide6.QtWidgets import QMessageBox

        from ..backup import create_backup, default_name
        from ..config import CONFIG_FILE, VOICES_DB
        from ..store.db import Store

        data_dir = Path(self.data_dir.text().strip() or self.settings.data_dir)
        path, _ = QFileDialog.getSaveFileName(self, "Sauvegarde", str(data_dir / default_name()), "Sauvegarde (*.zip)")
        if not path:
            return
        audio = QMessageBox.question(
            self, "Sauvegarde", "Inclure aussi les enregistrements audio ? (le fichier sera beaucoup plus gros)"
        ) == QMessageBox.StandardButton.Yes
        try:
            counts = create_backup(Path(path), Store(data_dir / "meetrec.db"), VOICES_DB, CONFIG_FILE, audio)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Sauvegarde", f"Sauvegarde impossible : {exc}")
            return
        QMessageBox.information(self, "Sauvegarde", f"{counts['meetings']} réunion(s) sauvegardée(s) dans :\n{path}")

    def _save(self) -> None:
        for attr, label in HOTKEYS:
            text = self.hotkeys[attr].text().strip()
            if text and parse_hotkey(text) is None:
                self.error.setText(f"Raccourci invalide pour « {label} » : {text}")
                return
        s = self.settings
        self.data_dir_changed = self.data_dir.text().strip() != s.data_dir
        s.data_dir = self.data_dir.text().strip() or s.data_dir
        s.mic_device = self.mic.currentData()
        s.hide_from_capture = self.hide_capture.isChecked()
        s.hide_when_sharing = self.hide_sharing.isChecked()
        for attr, _ in HOTKEYS:
            setattr(s, attr, self.hotkeys[attr].text().strip())
        s.stt_engine = self.stt_engine.currentData()
        s.whisper_model = self.whisper_model.currentData()
        s.whisper_device = self.whisper_device.currentData()
        s.languages = self.languages.text().strip() or "fr,en,ar"
        s.darija_model = self.darija_model.text().strip()
        s.translate_english = self.translate_english.isChecked()
        s.cloud_base_url = self.cloud_base_url.text().strip().rstrip("/")
        s.cloud_model = self.cloud_model.text().strip()
        s.diarize = self.diarize.isChecked()
        s.llm_engine = self.llm_engine.currentData()
        s.claude_model = self.claude_model.text().strip()
        s.openai_base_url = self.openai_url.text().strip().rstrip("/")
        s.openai_model = self.openai_model.text().strip()
        s.llm_fast_model = self.fast_model.text().strip()
        try:
            s.llm_max_prompt_chars = max(4000, int(self.max_chars.text().strip()))
        except ValueError:
            pass
        s.server_url = self.server_url.text().strip().rstrip("/")
        s.ollama_url = self.ollama_url.text().strip().rstrip("/")
        s.ollama_model = self.ollama_model.text().strip()
        s.export_md = self.export_md.isChecked()
        s.export_docx = self.export_docx.isChecked()
        s.screen_keep_images = self.keep_screens.isChecked()
        s.correct_transcript = self.correct.isChecked()
        s.email_enabled = self.email_enabled.isChecked()
        s.email_address = self.email_address.text().strip()
        s.save()
        set_secret(SECRET_OPENAI, self.openai_key.text().strip())
        set_secret(SECRET_SERVER, self.server_token.text().strip())
        set_secret(SECRET_GMAIL, self.email_password.text().strip())
        set_secret(SECRET_CALENDAR, self.calendar.text().strip())
        set_secret(SECRET_CLOUD_STT, self.cloud_key.text().strip())
        set_secret(SECRET_ANTHROPIC, self.anthropic_key.text().strip())
        self.accept()
