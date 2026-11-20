"""Point d'entrée de la version installée (PyInstaller) : lance MeetRec comme `python -m meetrec`.

`MeetRec.exe --selftest <fichier>` vérifie que les bibliothèques embarquées se chargent (Whisper, voix, GPU…).
"""
import sys


def selftest(report_path: str) -> int:
    import importlib

    lines, failed = [], False
    for name in ("faster_whisper", "ctranslate2", "sherpa_onnx", "onnxruntime", "av", "docx", "keyring", "pycaw",
                 "pyaudiowpatch", "soxr", "httpx", "anthropic", "PySide6.QtMultimedia", "zoneinfo"):
        try:
            importlib.import_module(name)
            lines.append(f"ok  {name}")
        except Exception as exc:  # noqa: BLE001
            failed = True
            lines.append(f"ERR {name}: {exc}")
    try:
        from zoneinfo import ZoneInfo

        ZoneInfo("Europe/Paris")
        lines.append("ok  fuseaux horaires")
        from meetrec.pipeline.transcribe import local_whisper

        local_whisper._add_cuda_dll_dirs()
        import ctranslate2

        lines.append(f"ok  GPU CUDA visibles : {ctranslate2.get_cuda_device_count()}")
        from faster_whisper import WhisperModel  # noqa: F401
        import faster_whisper.vad  # noqa: F401
        from meetrec.pipeline.diarize import VoiceEmbedder  # noqa: F401
    except Exception as exc:  # noqa: BLE001
        failed = True
        lines.append(f"ERR contrôle : {exc}")
    with open(report_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return 1 if failed else 0


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--selftest":
        sys.exit(selftest(sys.argv[2]))
    from meetrec.__main__ import main

    sys.exit(main())
