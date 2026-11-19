# -*- mode: python ; coding: utf-8 -*-
"""Construction de MeetRec.exe (PyInstaller, dossier unique) : voir tools/build_installer.ps1."""
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules

root = Path(SPECPATH).parent
site = root / ".venv" / "Lib" / "site-packages"

datas, binaries, hiddenimports = [], [], []
for package in ("faster_whisper", "ctranslate2", "sherpa_onnx", "onnxruntime", "av", "docx", "tzdata",
                "tokenizers", "pycaw", "comtypes", "pyaudiowpatch", "keyring"):
    try:
        d, b, h = collect_all(package)
    except Exception:  # paquet absent de cet environnement
        continue
    datas += d
    binaries += b
    hiddenimports += h
hiddenimports += collect_submodules("keyring.backends") + collect_submodules("meetrec")

# Bibliothèques CUDA (Whisper sur GPU NVIDIA) : livrées dans nvidia/<paquet>/bin, vues par local_whisper
for package in ("cublas", "cudnn", "cuda_nvrtc"):
    for dll in (site / "nvidia" / package / "bin").glob("*.dll"):
        binaries.append((str(dll), f"nvidia/{package}/bin"))

a = Analysis(
    [str(root / "installer" / "launcher.py")],
    pathex=[str(root)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=["tkinter", "matplotlib", "pytest", "PyInstaller", "IPython", "PySide6.QtWebEngineCore",
              "PySide6.QtWebEngineWidgets", "PySide6.Qt3DCore", "PySide6.QtQuick", "PySide6.QtQml"],
    noarchive=False,
)
pyz = PYZ(a.pure)
icon = root / "installer" / "meetrec.ico"
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="MeetRec",
    console=False,
    icon=str(icon) if icon.exists() else None,
)
coll = COLLECT(exe, a.binaries, a.datas, name="MeetRec")
