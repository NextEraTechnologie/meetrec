"""Réglages (JSON dans %APPDATA%\\MeetRec) et secrets (Gestionnaire d'identifiants Windows)."""
from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass, fields
from pathlib import Path

from . import APP_NAME

def _config_dir() -> Path:
    if os.environ.get("MEETREC_HOME"):  # serveur, Docker
        return Path(os.environ["MEETREC_HOME"])
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / APP_NAME
    return Path(os.environ.get("APPDATA") or Path.home()) / APP_NAME


CONFIG_DIR = _config_dir()
CONFIG_FILE = CONFIG_DIR / "settings.json"
MODELS_DIR = CONFIG_DIR / "models"
VOICES_DB = CONFIG_DIR / "voices.db"  # empreintes vocales : hors du dossier des réunions (souvent synchronisé)

# Noms des secrets stockés dans le Gestionnaire d'identifiants
SECRET_ANTHROPIC = "anthropic_api_key"
SECRET_CLOUD_STT = "cloud_stt_api_key"
SECRET_GMAIL = "gmail_app_password"
SECRET_CALENDAR = "calendar_source"  # lien iCal secret ou chemin d'un fichier .ics
SECRET_OPENAI = "llm_api_key"        # clé du fournisseur compatible OpenAI (OpenAI, OpenRouter, vLLM, Ollama…)
SECRET_SERVER = "server_token"       # jeton d'accès au serveur MeetRec (côté widget Windows)
SECRET_WORKER = "worker_token"       # jeton d'accès au worker GPU (côté serveur)
SECRET_WORKER_HOOK = "worker_hook"   # en-tête Authorization des adresses de démarrage/arrêt du GPU (ex. « Bearer rpa_… »)


def default_data_dir() -> str:
    if os.environ.get("MEETREC_DATA_DIR"):  # serveur, Docker
        return os.environ["MEETREC_DATA_DIR"]
    try:
        from PySide6.QtCore import QStandardPaths

        docs = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
    except ImportError:  # serveur sans interface graphique
        docs = ""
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

    llm_engine: str = "claude"          # "claude" | "hermes" | "openai" | "ollama" | "none"
    # Fournisseur compatible OpenAI (/chat/completions) : OpenAI, OpenRouter, Together, Groq, vLLM, LM Studio, Ollama…
    openai_base_url: str = "https://api.openai.com/v1"
    openai_model: str = ""
    llm_fast_model: str = ""            # modèle plus rapide pour traduction et correction (vide = le modèle principal)
    llm_max_prompt_chars: int = 120000  # taille maximale d'une demande ; à baisser pour un petit modèle local (contexte court)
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

    # Serveur MeetRec (le widget envoie l'audio au serveur au lieu de le traiter sur ce PC)
    server_url: str = ""                # ex. https://meetrec.mondomaine.fr ; vide = traitement sur ce PC
    # Côté serveur : worker GPU qui fait la transcription (vide = sur la machine du serveur)
    worker_url: str = ""
    worker_wake_url: str = ""           # POST pour démarrer le GPU à la demande (RunPod, script maison…) ; facultatif
    worker_stop_url: str = ""           # POST pour l'éteindre quand il n'y a plus rien à faire ; facultatif
    worker_idle_minutes: int = 5        # le worker s'éteint après ce délai sans travail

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


SECRETS_FILE = CONFIG_DIR / "secrets.json"  # serveur Linux sans trousseau : fichier en lecture seule pour son propriétaire


def _env_name(name: str) -> str:
    return "MEETREC_SECRET_" + name.upper()


def _file_secrets() -> dict[str, str]:
    try:
        return json.loads(SECRETS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def get_secret(name: str) -> str:
    """Secret : variable d'environnement MEETREC_SECRET_<NOM> (serveur, Docker), sinon Gestionnaire d'identifiants
    Windows, sinon fichier secrets.json (serveur sans trousseau)."""
    value = os.environ.get(_env_name(name), "")
    if value:
        return value
    try:
        import keyring

        value = keyring.get_password(APP_NAME, name) or ""
    except Exception:
        value = ""
    return value or _file_secrets().get(name, "")


def set_secret(name: str, value: str) -> None:
    stored = False
    try:
        import keyring

        if value:
            keyring.set_password(APP_NAME, name, value)
        else:
            try:
                keyring.delete_password(APP_NAME, name)
            except Exception:
                pass
        stored = True
    except Exception:
        pass  # pas de trousseau (serveur Linux) : repli sur le fichier
    secrets = _file_secrets()
    changed = False
    if value and not stored:
        secrets[name] = value
        changed = True
    elif not value and name in secrets:
        del secrets[name]
        changed = True
    if changed:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        SECRETS_FILE.write_text(json.dumps(secrets), encoding="utf-8")
        try:
            os.chmod(SECRETS_FILE, 0o600)
        except OSError:
            pass