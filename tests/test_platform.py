"""Couche plateforme : raccourcis, détection de partage, enregistreur macOS (avec faux périphériques), exclusion de capture."""
from __future__ import annotations

import os
import sys
import time
import types
from pathlib import Path

import numpy as np
import pytest

from meetrec.audio import MIC_PCM, RATE, SYS_PCM
from meetrec.platform import windows_list
from meetrec.platform.hotkey_parse import parse_hotkey, to_mac
from meetrec.platform.share_detect import sharing_in


@pytest.mark.parametrize("text,expected", [
    ("Ctrl+Alt+R", (0x1000 | 0x800, 15)),          # contrôle + option, touche R
    ("Control+Option+m", (0x1000 | 0x800, 46)),
    ("Cmd+Shift+Space", (0x100 | 0x200, 49)),
    ("Ctrl+F5", (0x1000, 96)),
    ("Ctrl+Alt+9", (0x1000 | 0x800, 25)),
])
def test_hotkeys_convert_to_carbon_codes(text, expected):
    assert to_mac(*parse_hotkey(text)) == expected


def test_every_letter_and_digit_has_a_mac_key_code():
    codes = []
    for ch in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789":
        mac = to_mac(*parse_hotkey(f"Ctrl+{ch}"))
        assert mac is not None, ch
        codes.append(mac[1])
    assert len(set(codes)) == 36  # aucune touche en double


def test_invalid_hotkeys_stay_invalid():
    assert parse_hotkey("R") is None and parse_hotkey("Ctrl+") is None and parse_hotkey("Ctrl+Alt+Truc") is None


def test_sharing_detected_from_macos_windows():
    assert sharing_in([("zoom.us", "zoom share toolbar window")])
    assert sharing_in([("Google Chrome", "meet.google.com is sharing your screen")])
    assert not sharing_in([("Safari", "Wikipédia"), ("zoom.us", "Zoom Workplace")])


def test_window_titles_name_the_app_on_macos(monkeypatch):
    monkeypatch.setattr(windows_list, "visible_windows", lambda: [("zoom.us", "Réunion équipe"), ("Finder", ""), ("", "")])
    monkeypatch.setattr(sys, "platform", "darwin")
    assert windows_list.window_titles() == ["zoom.us - Réunion équipe", "Finder"]
    monkeypatch.setattr(sys, "platform", "win32")
    assert windows_list.window_titles() == ["Réunion équipe"]


def test_open_path_uses_the_platform_opener(monkeypatch):
    from meetrec.platform import desktop

    calls = []
    monkeypatch.setattr(desktop.subprocess, "Popen", lambda cmd: calls.append(cmd))
    monkeypatch.setattr(desktop.sys, "platform", "darwin")
    desktop.open_path("/tmp/x")
    monkeypatch.setattr(desktop.sys, "platform", "linux")
    desktop.open_path("/tmp/y")
    assert calls == [["open", "/tmp/x"], ["xdg-open", "/tmp/y"]]


def test_config_dir_on_macos(monkeypatch):
    import importlib

    from meetrec import config

    monkeypatch.delenv("MEETREC_HOME", raising=False)
    monkeypatch.setattr(sys, "platform", "darwin")
    assert config._config_dir() == Path.home() / "Library" / "Application Support" / "MeetRec"
    monkeypatch.setenv("MEETREC_HOME", "/data/config")
    assert config._config_dir() == Path("/data/config")
    importlib.reload(config)  # remet les chemins de la plateforme réelle (les autres tests s'en servent)


# --- enregistreur macOS, avec un faux micro et un faux programme de capture du son ---
class FakeInputStream:
    instances: list = []

    def __init__(self, samplerate, channels, dtype, device, blocksize, callback):
        self.callback, self.rate = callback, samplerate
        FakeInputStream.instances.append(self)

    def start(self):
        pass

    def stop(self):
        pass

    def close(self):
        pass


@pytest.fixture
def fake_sounddevice(monkeypatch):
    module = types.ModuleType("sounddevice")
    module.query_devices = lambda device=None, kind=None: (
        {"name": "Micro de test", "default_samplerate": 48000.0, "max_input_channels": 1} if kind else
        [{"name": "Micro de test", "default_samplerate": 48000.0, "max_input_channels": 1},
         {"name": "Haut-parleurs", "default_samplerate": 48000.0, "max_input_channels": 0}])
    module.RawInputStream = FakeInputStream
    monkeypatch.setitem(sys.modules, "sounddevice", module)
    FakeInputStream.instances.clear()
    return module


def tap_script(tmp_path: Path, seconds: float = 3.0) -> list[str]:
    script = tmp_path / "faux_tap.py"
    script.write_text(
        "import sys, time\n"
        f"for _ in range(int({seconds} * 10)):\n"   # un bloc de 0,1 s toutes les 0,1 s, comme le vrai programme
        f"    sys.stdout.buffer.write((b'\\x10\\x10') * {RATE // 10})\n"
        "    sys.stdout.buffer.flush()\n"
        "    time.sleep(0.1)\n"
        "time.sleep(60)\n", encoding="utf-8")
    return [sys.executable, str(script)]


def test_mac_recorder_writes_mic_and_system_tracks(fake_sounddevice, monkeypatch, tmp_path):
    from meetrec.audio import recorder_mac

    monkeypatch.setattr(recorder_mac, "tap_command", lambda: tap_script(tmp_path))
    monkeypatch.setattr(recorder_mac, "screen_recording_allowed", lambda: True)
    rec = recorder_mac.MacRecorder()
    folder = tmp_path / "reunion"
    rec.start(folder, "")
    assert rec.sources == {"mic": "Micro de test", "sys": "Son du système"} and rec.state == "recording"
    stream = FakeInputStream.instances[0]
    for _ in range(10):  # 1 s de micro à 48 kHz, par blocs de 0,1 s
        stream.callback(np.full((4800, 1), 3000, dtype=np.int16), 4800, None, None)
        time.sleep(0.1)
    duration = rec.stop()
    assert rec.state == "idle" and 0.9 < duration < 3.0
    total = int(duration * RATE)
    mic, sysb = (folder / MIC_PCM).stat().st_size // 2, (folder / SYS_PCM).stat().st_size // 2
    # les deux pistes couvrent toute la durée ; le faux programme peut avoir mis jusqu'à 0,5 s de son en tampon avant le début
    assert abs(mic - total) <= RATE // 10 and total - RATE // 10 <= sysb <= total + RATE
    audio = np.frombuffer((folder / SYS_PCM).read_bytes(), dtype="<i2")
    assert (np.abs(audio.astype(int) - 0x1010) <= 2).sum() > RATE // 2  # le son du programme de capture est dans la piste « PC »


def test_mac_recorder_mutes_the_mic_but_keeps_system_sound(fake_sounddevice, monkeypatch, tmp_path):
    from meetrec.audio import recorder_mac

    monkeypatch.setattr(recorder_mac, "tap_command", lambda: tap_script(tmp_path, 3.0))
    monkeypatch.setattr(recorder_mac, "screen_recording_allowed", lambda: True)
    rec = recorder_mac.MacRecorder()
    rec.start(tmp_path / "m", "")
    rec.mic_muted = True
    FakeInputStream.instances[0].callback(np.full((4800, 1), 9000, dtype=np.int16), 4800, None, None)
    time.sleep(1.5)
    rec.stop()
    mic = np.frombuffer((tmp_path / "m" / MIC_PCM).read_bytes(), dtype="<i2")
    assert not mic.any()  # micro coupé : que du silence
    assert np.frombuffer((tmp_path / "m" / SYS_PCM).read_bytes(), dtype="<i2").any()


def test_mac_recorder_explains_missing_system_sound(fake_sounddevice, monkeypatch, tmp_path):
    from meetrec.audio import recorder_mac

    monkeypatch.setattr(recorder_mac, "tap_command", lambda: None)
    rec = recorder_mac.MacRecorder()
    rec.start(tmp_path / "a", "")
    assert list(rec.sources) == ["mic"] and "introuvable" in rec.sys_error
    rec.stop()
    monkeypatch.setattr(recorder_mac, "tap_command", lambda: [sys.executable, "-c", "import sys; sys.stderr.write('refusé\\n'); sys.exit(2)"])
    monkeypatch.setattr(recorder_mac, "screen_recording_allowed", lambda: True)
    rec.start(tmp_path / "b", "")
    assert list(rec.sources) == ["mic"] and rec.sys_error == "refusé"
    rec.stop()
    monkeypatch.setattr(recorder_mac, "screen_recording_allowed", lambda: False)
    rec.start(tmp_path / "c", "")
    assert "Enregistrement de l'écran" in rec.sys_error
    rec.stop()


def test_mac_recorder_fails_without_any_device(monkeypatch, tmp_path):
    from meetrec.audio import recorder_mac
    from meetrec.audio.recorder import RecorderError

    module = types.ModuleType("sounddevice")
    module.query_devices = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("pas de micro"))
    monkeypatch.setitem(sys.modules, "sounddevice", module)
    monkeypatch.setattr(recorder_mac, "tap_command", lambda: None)
    with pytest.raises(RecorderError):
        recorder_mac.MacRecorder().start(tmp_path / "x", "")


def test_tap_command_finds_the_helper_next_to_the_app(monkeypatch, tmp_path):
    from meetrec.audio import recorder_mac

    helper = tmp_path / "meetrec-audiotap"
    helper.write_text("#!/bin/sh\n")
    helper.chmod(0o755)
    monkeypatch.setenv("MEETREC_AUDIOTAP", str(helper))
    assert recorder_mac.tap_command() == [str(helper)]
    monkeypatch.setenv("MEETREC_AUDIOTAP", str(tmp_path / "absent"))
    assert recorder_mac.tap_command() in (None, [str(Path(recorder_mac.__file__).resolve().parents[2] / "macos" / "audiotap" / "meetrec-audiotap")])


def test_microphone_list_and_recorder_choice(fake_sounddevice, monkeypatch):
    from meetrec.audio import recorder, recorder_mac

    assert recorder_mac.list_microphones() == ["Micro de test"]  # la sortie sans entrée est écartée
    monkeypatch.setattr(sys, "platform", "linux")
    assert type(recorder.make_recorder()) is recorder.Recorder
    monkeypatch.setattr(sys, "platform", "darwin")
    assert type(recorder.make_recorder()) is recorder_mac.MacRecorder
    assert recorder.list_microphones() == ["Micro de test"]


# --- uniquement sur un vrai Mac ---
@pytest.mark.skipif(sys.platform != "darwin", reason="NSWindow : macOS seulement")
def test_real_window_is_excluded_from_capture_on_macos():
    from PySide6.QtWidgets import QApplication, QWidget

    from meetrec.platform.capture_exclusion import CaptureExclusionFilter, is_excluded, set_excluded

    app = QApplication.instance() or QApplication([])
    widget = QWidget()
    widget.resize(200, 80)
    widget.show()
    app.processEvents()
    assert set_excluded(widget, True) and is_excluded(widget)
    assert set_excluded(widget, False) and not is_excluded(widget)
    filt = CaptureExclusionFilter(True)
    app.installEventFilter(filt)
    other = QWidget()
    other.show()
    app.processEvents()
    assert is_excluded(other)  # le filtre l'applique à toute nouvelle fenêtre
    app.removeEventFilter(filt)


@pytest.mark.skipif(sys.platform != "darwin", reason="Quartz : macOS seulement")
def test_real_window_list_and_hotkeys_do_not_crash_on_macos():
    from meetrec.platform.hotkeys import HotkeyManager

    assert isinstance(windows_list.visible_windows(), list)
    manager = HotkeyManager()
    assert manager.register("Ctrl+Alt+Shift+F9", lambda: None)  # Carbon : aucune autorisation nécessaire
    assert not manager.register("Ctrl+Alt+Shift+F9", lambda: None)  # déjà réservé
    assert not manager.register("Ctrl+Alt+Truc", lambda: None)
    manager.unregister_all()
    assert manager.register("Ctrl+Alt+Shift+F9", lambda: None)  # libéré par unregister_all
    manager.unregister_all()
