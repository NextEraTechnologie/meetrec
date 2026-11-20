"""Réglages (JSON dans %APPDATA%\\MeetRec) et secrets (Gestionnaire d'identifiants Windows)."""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, fields
from pathlib import Path

from . import APP_NAME

CONFIG_DIR = Path(os.environ.get("APPDATA", str(Path.home()))) / APP_NAME
CONFIG_FILE = CONFIG_DIR / "settings.json"
MODELS_DIR = CONFIG_DIR / "models"
VOICES_DB = CONFIG_DIR / "voices.db"  # empreintes vocales : hors du dossier des réunions (souvent synchronisé)

# Noms des secrets stockés dans le Gestionnaire d'identifiants
SECRET_ANTHROPIC = "anthropic_api_key"
SECRET_CLOUD_STT = "cloud_stt_api_key"
SECRET_GMAIL = "gmail_app_password"
SECRET_CALENDAR = "calendar_source"  # lien iCal secret ou chemin d'un fichier .ics


def default_data_dir() -> str:
    from PySide6.QtCore import QStandardPaths

    docs = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
    return str(Path(docs or Path.home() / "Documents") / "Reunions")


@dataclass
class Settings:
    data_dir: str = ""
    mic_device: str = ""  # vide = micro par défaut de Windows
    hide_from_capture: bool = True
    hide_when_sharing: bool = True      # masquer toutes les fenêtres de MeetRec tant qu'un partage d'écran est en cours

    hotkey_toggle: str = "Ctrl+Alt+R"   # démarrer / arrêter
    hotkey_pause: str = "Ctrl+Alt+P"    # pause / reprise
    hotkey_marker: str = "Ctrl+Alt+M"   # poser un marqueur
    hotkey_hide: str = "Ctrl+Alt+H"     # masquer / afficher le widget

    stt_engine: str = "local"           # "local" | "cloud"
    whisper_model: str = "large-v3-turbo"
    whisper_device: str = "auto"        # "auto" | "cuda" | "cpu"
    languages: str = "fr,en,ar"         # langues parlées en réunion ; chaque passage est rattaché à l'une d'elles
    darija_model: str = ""              # modèle faster-whisper spécialisé darija (dossier ou identifiant Hugging Face)
    translate_english: bool = False     # traduire aussi les passages anglais en français
    # Fournisseur cloud : toute API compatible OpenAI /audio/transcriptions
    cloud_base_url: str = "https://api.openai.com/v1"
    cloud_model: str = "whisper-1"
    diarize: bool = True
    # Séparation des voix en deux temps : un regroupement initial volontairement trop fin, puis
    # une fusion des groupes dont les empreintes vocales se ressemblent (voir pipeline/diarize.py).
    # Seuils mesurés avec tools/probe_voices.py : une même personne reste au-dessus de 0,41 même
    # en changeant de langue, deux personnes différentes restent sous 0,23.
    voice_cluster_threshold: float = 0.5   # regroupement initial (plus bas = plus de groupes)
    voice_merge_threshold: float = 0.32    # deux groupes plus ressemblants que cela = même personne
    voice_recognition: bool = True         # nommer d'office les voix déjà mémorisées
    voice_match_threshold: float = 0.35    # ressemblance minimale avec une voix mémorisée

    llm_engine: str = "claude"          # "claude" | "hermes" | "ollama" | "none"
    hermes_path: str = ""               # vide = hermes.exe trouvé automatiquement
    hermes_reasoning: str = "low"       # effort de raisonnement demandé à ChatGPT via Hermes
    claude_model: str = "claude-opus-5-5"
    ollama_url: str = "http://localhost:11434"
    ollama_model: str = "qwen2.5:7b"

    export_md: bool = True
    export_docx: bool = True

    correct_transcript: bool = True     # faire corriger noms, sigles et chiffres avant le compte rendu (si un contexte existe)

    screen_keep_images: bool = False   # garder les captures d'écran après lecture (sinon : supprimées, notes conservées)

    email_enabled: bool = False        # envoyer le compte rendu par Gmail à soi-même, une fois la réunion traitée
    email_address: str = ""             # adresse Gmail : expéditeur et destinataire

    widget_x: int = -1
    widget_y: int = -1

    @classmethod
    def load(cls) -> "Settings":
        s = cls()
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            known = {f.name for f in fields(cls)}
            for k, v in data.items():
                if k in known:
                    setattr(s, k, v)
        except (OSError, ValueError):
            pass
        if not s.data_dir:
            s.data_dir = default_data_dir()
        return s

    def save(self) -> None:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        CONFIG_FILE.write_text(json.dumps(asdict(self), indent=2, ensure_ascii=False), encoding="utf-8")


def get_secret(name: str) -> str:
    try:
        import keyring

        return keyring.get_password(APP_NAME, name) or ""
    except Exception:
        return ""


def set_secret(name: str, value: str) -> None:
    import keyring

    if value:
        keyring.set_password(APP_NAME, name, value)
    else:
        try:
            keyring.delete_password(APP_NAME, name)
        except Exception:
            pass
