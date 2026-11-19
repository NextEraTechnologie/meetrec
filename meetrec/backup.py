"""Sauvegarde : base des réunions, empreintes de voix, réglages et historique lisible, dans un seul zip.

Le dossier des réunions est souvent synchronisé (OneDrive), mais cela ne sauvegarde ni la base ni les
empreintes de voix, qui vivent dans %APPDATA%\\MeetRec. Le zip contient :
  meetrec.db      base des réunions (transcriptions, locuteurs, marqueurs, comptes rendus)
  voices.db       empreintes vocales mémorisées
  settings.json   réglages (jamais les mots de passe : ils restent dans le Gestionnaire d'identifiants)
  historique/     un fichier Markdown lisible par réunion
  reunions/       (facultatif) les enregistrements audio
"""
from __future__ import annotations

import shutil
import sqlite3
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path

from . import APP_NAME
from .store.db import Store

README = """Sauvegarde MeetRec du {when}

Contenu : meetrec.db (réunions), voices.db (empreintes de voix), settings.json (réglages),
historique/ (comptes rendus et transcriptions en Markdown){audio}.

Pour restaurer : fermer MeetRec, puis lancer
    python -m tools.restore_backup "<ce fichier .zip>"
Les fichiers actuels sont d'abord copiés en .avant-restauration.
Les mots de passe (Gmail, clés API, calendrier) ne sont pas inclus : à ressaisir dans Réglages.
"""


def _copy_database(source: Path, destination: Path) -> bool:
    """Copie cohérente d'une base SQLite, même si l'application l'utilise."""
    if not source.exists():
        return False
    src = sqlite3.connect(source, timeout=10)
    dst = sqlite3.connect(destination)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    return True


def _safe(text: str) -> str:
    from .app import safe_filename

    return safe_filename(text)[:80]


def default_name() -> str:
    return f"{APP_NAME}-sauvegarde-{datetime.now():%Y-%m-%d_%H%M}.zip"


def create_backup(destination: Path, store: Store, voices_db: Path, settings_file: Path,
                  include_audio: bool = False) -> dict[str, int]:
    """Écrit la sauvegarde dans `destination`. Renvoie le nombre de réunions et de fichiers audio inclus."""
    from .export import build_markdown

    meetings = store.list_meetings()
    audio_files = 0
    with tempfile.TemporaryDirectory(prefix="meetrec-backup-") as tmp, \
            zipfile.ZipFile(destination, "w", zipfile.ZIP_DEFLATED) as archive:
        tmp_dir = Path(tmp)
        for name, source in (("meetrec.db", store.path), ("voices.db", voices_db)):
            if _copy_database(source, tmp_dir / name):
                archive.write(tmp_dir / name, name)
        if settings_file.exists():
            archive.write(settings_file, "settings.json")
        for m in meetings:
            started = datetime.fromisoformat(m["started_at"])
            name = f"historique/{started:%Y-%m-%d_%H%M} {_safe(m['title'])}.md"
            archive.writestr(name, build_markdown(store, m["id"]))
            folder = Path(m["folder"])
            if include_audio and folder.is_dir():
                for path in sorted(folder.iterdir()):
                    if path.is_file() and path.suffix.lower() in (".opus", ".wav", ".json", ".md", ".docx"):
                        archive.write(path, f"reunions/{folder.name}/{path.name}")
                        audio_files += path.suffix.lower() in (".opus", ".wav")
        archive.writestr("LISEZMOI.txt", README.format(
            when=f"{datetime.now():%d/%m/%Y à %H:%M}", audio=", reunions/ (enregistrements)" if include_audio else ""))
    return {"meetings": len(meetings), "audio": audio_files}


def restore_backup(archive_path: Path, database: Path, voices_db: Path, settings_file: Path) -> list[str]:
    """Remet en place base, voix et réglages (MeetRec doit être fermé). Renvoie les fichiers restaurés."""
    restored = []
    with zipfile.ZipFile(archive_path) as archive:
        names = set(archive.namelist())
        if "meetrec.db" not in names:
            raise ValueError("Ce fichier n'est pas une sauvegarde MeetRec (meetrec.db absent).")
        for member, target in (("meetrec.db", database), ("voices.db", voices_db), ("settings.json", settings_file)):
            if member not in names:
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists():
                shutil.copy2(target, target.with_name(target.name + ".avant-restauration"))
            target.write_bytes(archive.read(member))
            restored.append(str(target))
        # Les audio de reunions/ ne sont pas replacés : les dossiers d'origine existent encore, ou le zip s'ouvre à la main
    return restored
