"""Petites actions de bureau selon la plateforme : ouvrir un dossier."""
from __future__ import annotations

import os
import subprocess
import sys


def open_path(path: str) -> None:
    if sys.platform == "win32":
        os.startfile(path)  # noqa: S606
    elif sys.platform == "darwin":
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])