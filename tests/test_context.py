"""Correction de la transcription, contexte (visio, calendrier), sauvegarde, Hermes par fichier."""
from __future__ import annotations

import sqlite3
import zipfile
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from meetrec import context
from meetrec.backup import create_backup, restore_backup
from meetrec.pipeline.correct import acceptable, build_context, correct_segments
from meetrec.pipeline.summarize.hermes import HermesLLM
from meetrec.store.db import Store


class ScriptedLLM:
    name = "scripted"
    max_prompt_chars = 60000

    def __init__(self, answer: str):
        self.answer = answer
        self.prompts: list[tuple[str, str]] = []

    def complete(self, system: str, user: str) -> str:
        self.prompts.append((system, user))
        return self.answer


def rows():
    return [
        dict(id=1, speaker="mic:0", text="On valide le budget avec Jean Dupond demain matin.", lang="fr"),
        dict(id=2, speaker="sys:0", text="Le projet s'appelle Orion Sync pour le client.", lang="fr"),
        dict(id=3, speaker="sys:0", text="شكرا بزاف", lang="ar"),
    ]


def test_acceptable_keeps_small_fixes_and_rejects_rewrites():
    assert acceptable("Le projet s'appelle Orion Sink.", "Le projet s'appelle Orion Sync.")
    assert not acceptable("Le projet s'appelle Orion Sink.", "Le projet s'appelle Orion Sink.")
    assert not acceptable("On valide le budget demain.", "Nous devons absolument valider ce budget très tôt demain matin sans faute.")
    assert not acceptable("On valide le budget demain.", "[inaudible]")
    assert not acceptable("On valide le budget demain.", "")


def test_correct_segments_applies_only_valid_fixes():
    llm = ScriptedLLM("0\tOn valide le budget avec Jean Dupont demain matin.\n"
                      "1\tTout autre chose que ce que la personne a dit, réécrit entièrement.\n"
                      "2\tdéjà arabe : ignoré")
    speakers = {"mic:0": "Moi", "sys:0": "Autres"}
    fixes = correct_segments(llm, rows(), speakers, build_context(["Jean Dupont"], "Projet Orion Sync"))
    assert fixes == {1: "On valide le budget avec Jean Dupont demain matin."}
    system, user = llm.prompts[0]
    assert "Jean Dupont" in system and "Orion Sync" in system  # le contexte accompagne la demande
    assert "*0\t" in user and "*2\t" not in user  # le passage en darija n'est pas à corriger


def test_correct_segments_strips_copied_speaker_name_and_reports_batches():
    llm = ScriptedLLM("0\tMoi : On valide le budget avec Jean Dupont demain matin.")
    got = []
    correct_segments(llm, rows(), {"mic:0": "Moi", "sys:0": "Autres"}, "ctx", on_batch=got.append)
    assert got == [{1: "On valide le budget avec Jean Dupont demain matin."}]


def test_store_keeps_original_text_when_corrected(tmp_path: Path):
    store = Store(tmp_path / "m.db")
    mid = store.create_meeting("T", "2026-11-17T10:00:00", str(tmp_path))
    store.replace_transcript(mid, [dict(start=0, end=2, speaker="mic:0", text="Orion Sink", lang="fr")], {"mic:0": "Moi"})
    sid = store.list_segments(mid)[0]["id"]
    store.set_corrections({sid: "Orion Sync"})
    store.set_corrections({sid: "Orion Sync 2"})
    seg = store.list_segments(mid)[0]
    assert (seg["text"], seg["text_raw"]) == ("Orion Sync 2", "Orion Sink")


# --- fenêtres de visio ---
@pytest.mark.parametrize("window,expected", [
    ("Revue sprint | Microsoft Teams", "Revue sprint"),
    ("Chat | Microsoft Teams", ""),
    ("Meet - Point client - Google Chrome", "Point client"),
    ("Meet - abc-defg-hij - Google Chrome", ""),
    ("Bloc-notes", ""),
    ("Zoom Meeting", ""),
])
def test_visio_title(window, expected):
    assert context.visio_title(window) == expected


# --- calendrier ---
ICS = """BEGIN:VCALENDAR
BEGIN:VEVENT
UID:one
DTSTART;TZID=Europe/Paris:20261117T100000
DTEND;TZID=Europe/Paris:20261117T110000
SUMMARY:Comité budget
ORGANIZER;CN="Alice Martin":mailto:alice@ex.com
ATTENDEE;CN=Jean Dupont;PARTSTAT=ACCEPTED:mailto:jean@ex.com
ATTENDEE:mailto:marie.curie@ex.com
ATTENDEE;CN=Moi Meme:mailto:moi@ex.com
ATTENDEE;CUTYPE=RESOURCE;CN=Salle 3:mailto:salle3@ex.com
END:VEVENT
BEGIN:VEVENT
UID:weekly
DTSTART:20261102T080000Z
DTEND:20261102T083000Z
RRULE:FREQ=WEEKLY;BYDAY=MO,WE
SUMMARY:Point d'équipe
ATTENDEE;CN=Paul Durand:mailto:paul@ex.com
END:VEVENT
BEGIN:VEVENT
UID:allday
DTSTART;VALUE=DATE:20261117
SUMMARY:Férié
END:VEVENT
END:VCALENDAR
"""


def test_find_event_with_timezone_and_attendees():
    paris = ZoneInfo("Europe/Paris")
    event = context.find_event(ICS, datetime(2026, 11, 17, 10, 5, tzinfo=paris), own_names=("moi@ex.com", "Moi Meme"))
    assert event.title == "Comité budget"
    assert event.attendees == ["Alice Martin", "Jean Dupont", "Marie Curie"]  # ni la salle ni soi-même
    assert context.find_event(ICS, datetime(2026, 11, 17, 13, 0, tzinfo=paris)) is None


def test_find_event_expands_weekly_recurrence():
    utc = ZoneInfo("UTC")
    wednesday = context.find_event(ICS, datetime(2026, 11, 18, 8, 10, tzinfo=utc))
    assert wednesday and wednesday.title == "Point d'équipe" and wednesday.attendees == ["Paul Durand"]
    assert context.find_event(ICS, datetime(2026, 11, 19, 8, 10, tzinfo=utc)) is None  # jeudi


def test_gather_reads_calendar_once_and_names_the_meeting(tmp_path: Path):
    ics = tmp_path / "agenda.ics"
    ics.write_text(ICS, encoding="utf-8")
    folder = tmp_path / "reunion"
    first = context.gather(folder, "2026-11-17T10:05:00+01:00", str(ics))
    assert first["event_title"] == "Comité budget" and "Jean Dupont" in first["participants"]
    ics.write_text("", encoding="utf-8")  # le calendrier n'est plus relu
    again = context.gather(folder, "2026-11-17T10:05:00+01:00", str(ics))
    assert again["participants"] == first["participants"]
    assert context.context_title(again) == "Comité budget"
    assert context.DEFAULT_TITLE.match("Réunion du 17/11/2026 à 10:05")


def test_gather_survives_a_broken_calendar(tmp_path: Path):
    data = context.gather(tmp_path, "2026-11-17T10:05:00", str(tmp_path / "absent.ics"))
    assert "participants" not in data and data.get("calendar_error")


def test_context_title_falls_back_to_single_visio_window():
    assert context.context_title({"windows": ["Revue sprint | Microsoft Teams"]}) == "Revue sprint"
    assert context.context_title({"windows": ["A | Microsoft Teams", "B | Microsoft Teams"]}) == ""


def test_summarize_corrects_with_calendar_context_then_summarizes(monkeypatch, tmp_path: Path):
    from meetrec import config
    from meetrec.config import Settings
    from meetrec.pipeline import job
    from meetrec.pipeline import summarize as summarize_pkg

    ics = tmp_path / "agenda.ics"
    ics.write_text(ICS, encoding="utf-8")
    monkeypatch.setattr(config, "get_secret", lambda name: str(ics) if name == config.SECRET_CALENDAR else "")

    class Fake(ScriptedLLM):
        def complete(self, system, user):
            self.prompts.append((system, user))
            if "corriges la transcription" in system:
                return "0\tOn valide le budget avec Jean Dupont demain matin."
            return "## Résumé\nok"

    llm = Fake("")
    monkeypatch.setattr(summarize_pkg, "make_llm", lambda settings, role="main": llm)
    store = Store(tmp_path / "m.db")
    folder = tmp_path / "reunion"
    folder.mkdir()
    mid = store.create_meeting("Réunion du 17/11/2026 à 10:05", "2026-11-17T10:05:00+01:00", str(folder))
    store.replace_transcript(
        mid, [dict(start=0, end=3, speaker="mic:0", text="On valide le budget avec Jean Dupond demain matin.", lang="fr")],
        {"mic:0": "Moi"})
    steps = []
    warning = job.summarize(mid, Settings(email_address="moi@ex.com"), store, steps.append)
    assert warning == ""
    meeting = store.get_meeting(mid)
    assert meeting["title"] == "Comité budget"  # titre par défaut remplacé par celui du calendrier
    assert store.list_segments(mid)[0]["text"] == "On valide le budget avec Jean Dupont demain matin."
    assert "Correction de la transcription…" in steps
    summary_system, summary_user = llm.prompts[-1]
    assert "Jean Dupont" in summary_user and "Alice Martin" in summary_user
    assert "Jean Dupont" in summary_user and "Dupond" not in summary_user  # le résumé part de la version corrigée


def test_summarize_skips_correction_without_context(monkeypatch, tmp_path: Path):
    from meetrec import config
    from meetrec.config import Settings
    from meetrec.pipeline import job
    from meetrec.pipeline import summarize as summarize_pkg

    monkeypatch.setattr(config, "get_secret", lambda name: "")
    llm = ScriptedLLM("## Résumé\nok")
    monkeypatch.setattr(summarize_pkg, "make_llm", lambda settings, role="main": llm)
    store = Store(tmp_path / "m.db")
    mid = store.create_meeting("Réunion", "2026-11-17T10:05:00", str(tmp_path))
    store.replace_transcript(
        mid, [dict(start=0, end=3, speaker="mic:0", text="On valide le budget demain matin.", lang="fr")], {"mic:0": "Moi"})
    job.summarize(mid, Settings(), store, lambda _m: None)
    assert len(llm.prompts) == 1  # seulement le compte rendu : sans contexte, pas de passe de correction


# --- sauvegarde ---
def test_backup_and_restore_roundtrip(tmp_path: Path):
    store = Store(tmp_path / "data" / "meetrec.db")
    folder = tmp_path / "data" / "2026-11-17_100000"
    folder.mkdir()
    (folder / "audio.opus").write_bytes(b"opus")
    mid = store.create_meeting("Comité", "2026-11-17T10:00:00", str(folder))
    store.replace_transcript(mid, [dict(start=0, end=2, speaker="mic:0", text="Bonjour", lang="fr")], {"mic:0": "Moi"})
    voices = tmp_path / "voices.db"
    sqlite3.connect(voices).executescript("CREATE TABLE t(x); INSERT INTO t VALUES (7);")
    settings = tmp_path / "settings.json"
    settings.write_text('{"languages": "fr"}', encoding="utf-8")

    out = tmp_path / "sauvegarde.zip"
    counts = create_backup(out, store, voices, settings, include_audio=True)
    assert counts == {"meetings": 1, "audio": 1}
    with zipfile.ZipFile(out) as z:
        names = set(z.namelist())
    assert {"meetrec.db", "voices.db", "settings.json", "LISEZMOI.txt"} <= names
    assert any(n.startswith("historique/") and n.endswith("Comité.md") for n in names)
    assert f"reunions/{folder.name}/audio.opus" in names

    new_db, new_voices, new_settings = tmp_path / "r" / "meetrec.db", tmp_path / "r" / "voices.db", tmp_path / "r" / "s.json"
    restored = restore_backup(out, new_db, new_voices, new_settings)
    assert len(restored) == 3
    assert Store(new_db).get_meeting(mid)["title"] == "Comité"
    assert sqlite3.connect(new_voices).execute("SELECT x FROM t").fetchone() == (7,)


def test_restore_refuses_a_foreign_zip(tmp_path: Path):
    bad = tmp_path / "x.zip"
    with zipfile.ZipFile(bad, "w") as z:
        z.writestr("autre.txt", "x")
    with pytest.raises(ValueError):
        restore_backup(bad, tmp_path / "a.db", tmp_path / "b.db", tmp_path / "c.json")


# --- Hermes par fichier ---
def test_hermes_sends_long_prompt_through_a_file(monkeypatch, tmp_path: Path):
    fake = tmp_path / "hermes.exe"
    fake.write_text("x")
    seen = {}

    def fake_exec(self, command):
        seen["command"] = command
        seen["content"] = Path(command[command.index("--query-file") + 1]).read_text(encoding="utf-8")
        return "ok"

    monkeypatch.setattr(HermesLLM, "_exec", fake_exec)
    llm = HermesLLM(str(fake))
    long_text = "a" * 90000  # bien au-delà des 32 767 caractères d'une ligne de commande Windows
    assert llm.complete("Système", long_text) == "ok"
    assert all(len(arg) < 1000 for arg in seen["command"])
    assert "a" * 90000 in seen["content"]
    assert "-z" not in seen["command"]


# --- partage d'écran ---
def test_sharing_detection_from_control_windows():
    from meetrec.platform.share_detect import sharing_in

    assert not sharing_in([("Notepad", "Sans titre"), ("Chrome_WidgetWin_1", "Board - Jira"), ("ZPPTMainFrmWndClassEx", "Zoom Meeting")])
    assert sharing_in([("ZPFloatToolbarClass", "")])
    assert sharing_in([("Chrome_WidgetWin_1", "meet.google.com is sharing your screen")])
    assert sharing_in([("TeamsWnd", "Barre de contrôle du partage")])
    assert sharing_in([("X", "Vous partagez votre écran")])
