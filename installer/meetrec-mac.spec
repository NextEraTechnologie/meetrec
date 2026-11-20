# -*- mode: python ; coding: utf-8 -*-
"""MeetRec.app pour macOS (PyInstaller) : voir tools/build_macos.sh."""
import re
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules

root = Path(SPECPATH).parent
version = re.search(r'__version__ = "([^"]+)"', (root / "meetrec" / "__init__.py").read_text(encoding="utf-8")).group(1)

datas, binaries, hiddenimports = [], [], []
for package in ("faster_whisper", "ctranslate2", "sherpa_onnx", "onnxruntime", "av", "docx", "tzdata", "tokenizers",
                "keyring", "sounddevice", "pynput"):
    try:
        d, b, h = collect_all(package)
    except Exception:  # paquet absent de cet environnement
        continue
    datas += d
    binaries += b
    hiddenimports += h
hiddenimports += collect_submodules("keyring.backends") + collect_submodules("pynput") + collect_submodules("meetrec")
hiddenimports += ["objc", "AppKit", "Foundation", "Quartz", "CoreFoundation"]

# Programme de capture du son système (Swift), compilé avant : macos/audiotap/build.sh
tap = root / "macos" / "audiotap" / "meetrec-audiotap"
if tap.exists():
    binaries.append((str(tap), "."))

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
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="MeetRec", console=False)
coll = COLLECT(exe, a.binaries, a.datas, name="MeetRec")
icon = root / "installer" / "meetrec.icns"
app = BUNDLE(
    coll,
    name="MeetRec.app",
    icon=str(icon) if icon.exists() else None,
    bundle_identifier="fr.meetrec.app",
    version=version,
    info_plist={
        "CFBundleName": "MeetRec",
        "CFBundleDisplayName": "MeetRec",
        "CFBundleShortVersionString": version,
        "LSMinimumSystemVersion": "13.0",
        "LSUIElement": True,  # pas d'icône dans le Dock : le widget flottant et la barre des menus suffisent
        "NSHighResolutionCapable": True,
        "NSMicrophoneUsageDescription": "MeetRec enregistre votre voix pendant les réunions.",
        "NSScreenCaptureUsageDescription": "MeetRec capte le son des applications de visioconférence et, si vous l'activez, l'écran pour enrichir le compte rendu.",
        "NSAppleEventsUsageDescription": "MeetRec ouvre le dossier des réunions dans le Finder.",
    },
)