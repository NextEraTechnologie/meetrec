"""Restaure une sauvegarde MeetRec : python -m tools.restore_backup sauvegarde.zip  (MeetRec doit être fermé)."""
from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import QLockFile

from meetrec.backup import restore_backup
from meetrec.config import CONFIG_DIR, CONFIG_FILE, VOICES_DB, Settings


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    lock = QLockFile(str(CONFIG_DIR / "app.lock"))
    if not lock.tryLock(100):
        print("MeetRec est ouvert : fermez-le (icône de la zone de notification → Quitter) puis recommencez.")
        return 1
    settings = Settings.load()
    try:
        restored = restore_backup(Path(sys.argv[1]), Path(settings.data_dir) / "meetrec.db", VOICES_DB, CONFIG_FILE)
    finally:
        lock.unlock()
    print("Restauré :", *restored, sep="\n  ")
    return 0


if __name__ == "__main__":
    sys.exit(main())
