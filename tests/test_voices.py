from pathlib import Path

import numpy as np

from meetrec.export.document import speaking_time_lines
from meetrec.pipeline.diarize import Turn, match_voices, merge_voices, normalize, similarity, speech_of
from meetrec.pipeline.merge import is_default_name, resolve_names, speaking_time
from meetrec.store.voices import VoiceStore


def voice(*axes: float) -> np.ndarray:
    """Empreinte factice : direction dans un petit espace, normalisée."""
    return normalize(np.array(axes + (0.0,) * (6 - len(axes)), dtype=np.float32))


ALICE, BOB, CARL = voice(1, 0, 0), voice(0, 1, 0), voice(0, 0, 1)
ALICE_EN = voice(1, 0.6, 0.1)   # même personne dans une autre langue : ressemblance 0,85 avec ALICE
ALICE_FAR = voice(1, 0, 0, 0.9)  # même personne, autre micro : ressemblance 0,74


def test_merge_voices_joins_same_person_only():
    voices = {0: ALICE, 1: BOB, 2: ALICE_EN, 3: CARL}
    seconds = {0: 30.0, 1: 20.0, 2: 5.0, 3: 12.0}
    mapping = merge_voices(voices, seconds, threshold=0.32)
    assert mapping == {0: 0, 1: 1, 2: 0, 3: 3}  # le groupe 2 rejoint le 0, qui parle le plus
    # Seuil très haut : personne n'est fusionné
    assert merge_voices(voices, seconds, threshold=0.95) == {0: 0, 1: 1, 2: 2, 3: 3}
    assert merge_voices({}, {}, 0.3) == {}


def test_merge_voices_chains_through_weighted_centroid():
    # Trois fragments d'une même voix : une fois deux réunis, le troisième se rattache à l'ensemble
    a, b, c = voice(1, 0.2), voice(1, 0.7), voice(1, 1.3)
    mapping = merge_voices({0: a, 1: b, 2: c, 3: BOB}, {0: 10, 1: 10, 2: 10, 3: 10}, threshold=0.8)
    assert len({mapping[0], mapping[1], mapping[2]}) == 1 and mapping[3] == 3


def room(*axes: float) -> np.ndarray:
    """Voix captée dans une salle : une composante commune (l'acoustique) s'ajoute à la voix."""
    return normalize(np.array((1.0,) + axes + (0.0,) * (5 - len(axes)), dtype=np.float32))


def test_group_voices_separates_people_sharing_room_acoustics():
    from meetrec.pipeline.diarize import group_voices

    # Trois personnes, deux gros groupes chacune ; entre personnes la ressemblance vaut 0,5,
    # au-dessus du seuil de 0,32 mesuré sur des voix proches du micro
    voices = {0: room(1, 0, 0), 1: room(1, 0.1, 0), 2: room(0, 1, 0), 3: room(0.1, 1, 0),
              4: room(0, 0, 1), 5: room(0, 0.1, 1),
              6: room(0.6, 0.6, 0), 7: room(0, 0.2, 1)}  # petits groupes, dont un à cheval sur deux voix
    seconds = {0: 90, 1: 40, 2: 70, 3: 50, 4: 60, 5: 30, 6: 3, 7: 4}
    assert len(set(merge_voices(voices, seconds, 0.32).values())) == 1  # l'ancien réglage confond tout
    mapping = group_voices(voices, seconds, 0.32)
    assert len(set(mapping.values())) == 3
    assert mapping[0] == mapping[1] and mapping[2] == mapping[3] and mapping[4] == mapping[5]
    assert mapping[7] == mapping[4]            # le petit groupe rejoint la voix la plus proche
    assert mapping[6] in (mapping[0], mapping[2])


def test_group_voices_keeps_one_person_whole():
    from meetrec.pipeline.diarize import adaptive_threshold, group_voices

    # Une seule voix en plusieurs groupes : pas de deux familles nettes, on garde le seuil de base
    voices = {0: room(1, 0, 0), 1: room(1, 0.2, 0), 2: room(1, 0, 0.2), 3: room(1, 0.15, 0.15)}
    assert len(set(group_voices(voices, {0: 60, 1: 40, 2: 30, 3: 20}, 0.32).values())) == 1
    assert adaptive_threshold([0.9, 0.88, 0.91, 0.87, 0.9, 0.89], 0.32) == 0.32
    assert adaptive_threshold([0.5, 0.9], 0.32) == 0.32  # trop peu de mesures pour juger
    # Réunion courte : pas deux groupes assez longs, comportement d'origine
    assert group_voices({0: ALICE, 1: ALICE_EN, 2: BOB}, {0: 1.5, 1: 1.0, 2: 1.2}, 0.32) == {0: 0, 1: 0, 2: 2}


def test_match_voices_is_one_to_one_and_thresholded():
    known = [("Karim", ALICE), ("Sara", BOB)]
    found = match_voices({"sys:0": ALICE_EN, "sys:1": ALICE_FAR, "mic:0": CARL}, known, threshold=0.35)
    # Deux locuteurs ressemblent à Karim : seul le plus ressemblant prend le nom
    assert found == {"sys:0": "Karim"}
    assert match_voices({"sys:0": CARL}, known, 0.35) == {}
    assert match_voices({"sys:0": ALICE}, [], 0.35) == {}
    assert abs(similarity(ALICE, ALICE_EN) - 0.85) < 0.01


def test_resolve_names_priority():
    defaults = {"mic:0": "Moi", "sys:0": "Interlocuteur 1", "sys:1": "Interlocuteur 2"}
    voices = {"mic:0": CARL, "sys:0": ALICE_EN, "sys:1": BOB}
    known = [("Karim", ALICE)]
    names, recognized = resolve_names(defaults, voices, {}, {}, known, 0.32, 0.35)
    assert names == {"mic:0": "Moi", "sys:0": "Karim", "sys:1": "Interlocuteur 2"}
    assert recognized == {"sys:0": "Karim"}

    # Retraitement : les numéros de locuteur ont changé, le nom saisi suit la voix, pas le numéro
    old_names = {"sys:3": "Sara B.", "sys:4": "Interlocuteur 2", "mic:0": "Moi"}
    old_voices = {"sys:3": BOB, "sys:4": ALICE, "mic:0": CARL}
    names, recognized = resolve_names(defaults, voices, old_names, old_voices, known, 0.32, 0.35)
    assert names == {"mic:0": "Moi", "sys:0": "Karim", "sys:1": "Sara B."}

    # Un nom saisi l'emporte sur la reconnaissance automatique
    names, recognized = resolve_names(defaults, voices, {"sys:9": "Karim Alaoui"}, {"sys:9": ALICE}, known, 0.32, 0.35)
    assert names["sys:0"] == "Karim Alaoui" and recognized == {}

    # Reconnaissance désactivée
    assert resolve_names(defaults, voices, {}, {}, known, 0.32, 0.35, recognize=False)[0] == defaults
    # Sans empreintes (séparation des voix coupée) : on garde le nom saisi pour la même clé
    assert resolve_names({"mic:0": "Moi"}, {}, {"mic:0": "Yassine"}, {}, [], 0.32, 0.35)[0] == {"mic:0": "Yassine"}
    assert is_default_name("Locuteur 12") and is_default_name("Moi") and not is_default_name("Moi-même")


def test_speech_of_prefers_long_turns():
    audio = np.arange(16000 * 10, dtype=np.float32)
    turns = [Turn(0.0, 0.3, 0), Turn(1.0, 2.0, 0), Turn(3.0, 6.0, 0), Turn(6.0, 9.0, 1)]
    speech = speech_of(audio, turns, 0, limit=2.5)
    assert len(speech) == 16000 * 3 and speech[0] == 16000 * 3  # le tour de 3 s suffit, celui de 0,3 s est ignoré
    assert len(speech_of(audio, turns, 0)) == 16000 * 4
    assert len(speech_of(audio, turns, 7)) == 0


def test_speaking_time():
    rows = [
        dict(start=0, end=30, speaker="Karim", text="a"),
        dict(start=31, end=40, speaker="Karim", text="b"),   # même intervention
        dict(start=40, end=50, speaker="Moi", text="c"),
        dict(start=50, end=61, speaker="Karim", text="d"),
    ]
    stats = speaking_time(rows)
    assert [(s["speaker"], s["seconds"], s["turns"]) for s in stats] == [("Karim", 50, 2), ("Moi", 10, 1)]
    assert abs(stats[0]["share"] - 50 / 60) < 1e-9
    lines = speaking_time_lines(rows)
    assert lines[0] == "## Temps de parole"
    assert "- **Karim** — 00:50 (83%), 2 interventions" in lines and "- **Moi** — 00:10 (17%), 1 intervention" in lines
    assert speaking_time_lines(rows[:2]) == []  # un seul locuteur : pas de section
    assert speaking_time([]) == []


def test_voice_store(tmp_path: Path):
    store = VoiceStore(tmp_path / "voices.db")
    store.enroll("Karim", ALICE, "m1")
    store.enroll("karim", ALICE_FAR, "m1")  # même nom à la casse près : l'empreinte est affinée
    store.enroll("Sara", BOB, "m1")
    store.enroll("Karim", CARL, "autre-modele")  # les empreintes de modèles différents ne se mélangent pas
    profiles = store.profiles("m1")
    assert [(p.name, p.samples) for p in profiles] == [("Karim", 2), ("Sara", 1)]
    karim = profiles[0].embedding
    assert abs(float(np.linalg.norm(karim)) - 1) < 1e-5
    assert similarity(karim, ALICE) > 0.9 and similarity(karim, ALICE_FAR) > 0.9
    assert len(store.profiles()) == 3

    store.save_meeting("dossier-a", "m1", {"sys:0": ALICE, "mic:0": CARL}, {"sys:0": "Karim"})
    saved = store.meeting("dossier-a")
    assert set(saved) == {"sys:0", "mic:0"} and saved["sys:0"][1:] == ("m1", "Karim") and saved["mic:0"][2] == ""
    assert np.allclose(saved["sys:0"][0], ALICE)
    store.save_meeting("dossier-a", "m1", {"sys:1": BOB}, {})  # un retraitement remplace tout
    assert set(store.meeting("dossier-a")) == {"sys:1"}
    store.delete_meeting("dossier-a")
    assert store.meeting("dossier-a") == {}

    store.delete_profile(profiles[1].id)
    assert [p.name for p in store.profiles("m1")] == ["Karim"]
    store.save_meeting("dossier-b", "m1", {"sys:0": ALICE}, {})
    store.delete_all()
    assert store.profiles() == [] and store.meeting("dossier-b") == {}


def test_controller_rename_enrolls_voice(tmp_path: Path, monkeypatch):
    import meetrec.app as app_module
    from meetrec.config import Settings

    monkeypatch.setattr(app_module, "VOICES_DB", tmp_path / "voices.db")
    settings = Settings(data_dir=str(tmp_path / "reunions"))
    controller = app_module.Controller(settings)
    folder = str(tmp_path / "reunions" / "r1")
    mid = controller.store.create_meeting("R1", "2026-11-16T10:00:00", folder)
    controller.store.replace_transcript(
        mid, [dict(start=0, end=5, speaker="sys:0", text="bonjour")], {"sys:0": "Interlocuteur", "mic:0": "Moi"})
    controller.voices.save_meeting(folder, "m1", {"sys:0": ALICE}, {})

    assert controller.rename_speaker(mid, "sys:0", "Interlocuteur 2") is False  # nom automatique : rien à mémoriser
    assert controller.rename_speaker(mid, "mic:0", "Yassine") is False          # pas d'empreinte pour ce locuteur
    assert controller.rename_speaker(mid, "sys:0", "  Karim ") is True
    assert controller.store.speakers(mid)["sys:0"] == "Karim"
    assert [(p.name, p.samples) for p in controller.voices.profiles("m1")] == [("Karim", 1)]

    settings.voice_recognition = False
    assert controller.rename_speaker(mid, "sys:0", "Karim A.") is False
    assert len(controller.voices.profiles()) == 1

    controller.delete_meeting(mid)
    assert controller.store.get_meeting(mid) is None and controller.voices.meeting(folder) == {}


def test_resolve_names_no_key_carry_when_voices_present_but_no_old_voices():
    # Les numéros de locuteur changent d'un traitement à l'autre : sans empreintes anciennes, aucun report par clé
    defaults = {"sys:0": "Interlocuteur 1"}
    names, _ = resolve_names(defaults, {"sys:0": BOB}, {"sys:0": "Alice"}, {}, [], 0.32, 0.35)
    assert names == defaults


def test_resolve_names_carry_is_per_old_speaker_not_per_name():
    defaults = {"sys:0": "Interlocuteur 1", "sys:1": "Interlocuteur 2", "mic:0": "Moi"}
    voices = {"sys:0": ALICE, "sys:1": BOB, "mic:0": CARL}
    # Deux anciens locuteurs que l'utilisateur a appelés pareil gardent tous les deux leur nom
    names, _ = resolve_names(defaults, voices, {"sys:3": "Sara", "sys:4": "Sara"}, {"sys:3": BOB, "sys:4": ALICE},
                             [], 0.32, 0.35)
    assert names["sys:0"] == "Sara" and names["sys:1"] == "Sara"
    # Un nom déjà reporté n'est pas reproposé par la reconnaissance, quelle que soit la casse
    names, recognized = resolve_names(defaults, voices, {"sys:3": "Sara"}, {"sys:3": ALICE},
                                      [("sara", CARL)], 0.32, 0.35)
    assert names["sys:0"] == "Sara" and recognized == {} and names["mic:0"] == "Moi"


def test_typed_names_drops_automatically_recognized_names():
    from meetrec.pipeline.merge import typed_names

    old = {"sys:0": "karim", "sys:1": "Sara B.", "mic:0": "Moi", "sys:2": "Karim"}
    recognized = {"sys:0": "Karim", "sys:1": "", "mic:0": "", "sys:2": "Autre"}
    # sys:0 vient de la reconnaissance (casse près) ; sys:2 porte un nom différent : saisi à la main
    assert typed_names(old, recognized) == {"sys:1": "Sara B.", "mic:0": "Moi", "sys:2": "Karim"}
    # Conséquence : un nom reconnu ne bloque plus une voix mémorisée corrigée entre-temps
    defaults = {"sys:0": "Interlocuteur 1"}
    kept = typed_names({"sys:0": "Karim"}, {"sys:0": "Karim"})
    names, _ = resolve_names(defaults, {"sys:0": ALICE}, kept, {"sys:0": ALICE}, [("Sara", ALICE)], 0.32, 0.35)
    assert names["sys:0"] == "Sara"


def test_voice_store_rename_moves_contribution(tmp_path: Path):
    store = VoiceStore(tmp_path / "voices.db")
    store.enroll("Alice", ALICE, "m1", source=("dossier", "sys:0"))
    store.enroll("Bob", BOB, "m1", source=("dossier", "sys:0"))  # correction : c'était Bob
    assert [(p.name, p.samples) for p in store.profiles("m1")] == [("Bob", 1)]
    assert similarity(store.profiles("m1")[0].embedding, BOB) > 0.99

    # Si Alice a une autre contribution, elle ne perd que celle du locuteur renommé
    store.enroll("Alice", ALICE, "m1", source=("autre", "sys:1"))
    store.enroll("alice", ALICE_EN, "m1", source=("dossier", "sys:2"))
    store.enroll("Bob", CARL, "m1", source=("dossier", "sys:2"))  # sys:2 passe d'Alice à Bob
    by_name = {p.name: p for p in store.profiles("m1")}
    assert by_name["Alice"].samples == 1 and similarity(by_name["Alice"].embedding, ALICE) > 0.99
    assert by_name["Bob"].samples == 2

    # Une voix sans apport enregistré garde la moyenne incrémentale, et l'apport s'y ajoute sans la perdre
    store.enroll("Sara", ALICE, "m1")
    store.enroll("Sara", ALICE, "m1")
    store.enroll("Sara", BOB, "m1", source=("dossier", "sys:9"))
    sara = {p.name: p for p in store.profiles("m1")}["Sara"]
    assert sara.samples == 3 and similarity(sara.embedding, ALICE) > similarity(sara.embedding, BOB)

    ids = {p.name: p.id for p in store.profiles("m1")}
    store.delete_profile(ids["Bob"])
    with store._conn() as c:
        assert c.execute("SELECT COUNT(*) FROM contributions WHERE name = 'Bob'").fetchone()[0] == 0
    store.delete_all()
    with store._conn() as c:
        assert c.execute("SELECT COUNT(*) FROM contributions").fetchone()[0] == 0


def test_controller_rename_twice_corrects_profile(tmp_path: Path, monkeypatch):
    import meetrec.app as app_module
    from meetrec.config import Settings

    monkeypatch.setattr(app_module, "VOICES_DB", tmp_path / "voices.db")
    controller = app_module.Controller(Settings(data_dir=str(tmp_path / "reunions")))
    folder = str(tmp_path / "reunions" / "r1")
    mid = controller.store.create_meeting("R1", "2026-11-16T10:00:00", folder)
    controller.store.replace_transcript(mid, [dict(start=0, end=5, speaker="sys:0", text="bonjour")], {"sys:0": "Interlocuteur"})
    controller.voices.save_meeting(folder, "m1", {"sys:0": ALICE}, {})
    assert controller.rename_speaker(mid, "sys:0", "Alice") is True
    assert controller.rename_speaker(mid, "sys:0", "Bob") is True
    assert [p.name for p in controller.voices.profiles("m1")] == ["Bob"]
    assert similarity(controller.voices.profiles("m1")[0].embedding, ALICE) > 0.99


def test_recover_interrupted_queues_each_meeting_once(tmp_path: Path, monkeypatch):
    import meetrec.app as app_module
    from meetrec.config import Settings

    monkeypatch.setattr(app_module, "VOICES_DB", tmp_path / "voices.db")
    monkeypatch.setattr(app_module.Controller, "_next_job", lambda self: None)  # aucun QThread
    controller = app_module.Controller(Settings(data_dir=str(tmp_path / "reunions")))
    ids = {}
    for status in ("recording", "recorded", "processing"):
        folder = tmp_path / "reunions" / status
        folder.mkdir(parents=True)
        (folder / "mic.pcm").write_bytes(b"\0" * 64000)  # 2 s
        ids[status] = controller.store.create_meeting(status, "2026-11-16T10:00:00", str(folder))
        controller.store.update_meeting(ids[status], status=status)
    assert controller.recover_interrupted() == 3
    assert sorted(j[0] for j in controller._jobs) == sorted(ids.values())
    assert controller.store.get_meeting(ids["recording"])["status"] == "recorded"
    # Une réunion déjà en file ou en cours n'est pas remise en file
    controller.process(ids["recorded"])
    controller._running = 999
    controller.process(999)
    assert len(controller._jobs) == 3


def test_speakers_table_not_editable_while_busy(tmp_path: Path, monkeypatch):
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QTableWidget

    import meetrec.app as app_module
    from meetrec.config import Settings
    from meetrec.ui.history import HistoryWindow

    monkeypatch.setattr(app_module, "VOICES_DB", tmp_path / "voices.db")
    app = QApplication.instance() or QApplication([])
    controller = app_module.Controller(Settings(data_dir=str(tmp_path / "reunions")))
    mid = controller.store.create_meeting("R1", "2026-11-16T10:00:00", str(tmp_path / "reunions" / "r1"))
    controller.store.replace_transcript(mid, [dict(start=0, end=5, speaker="mic:0", text="bonjour")], {"mic:0": "Moi"})
    window = HistoryWindow(controller)
    for status, editable in (("processing", False), ("done", True), ("recorded", False), ("recording", False), ("error", True)):
        controller.store.update_meeting(mid, status=status)
        window._show(mid)
        app.processEvents()
        none = window.speakers.editTriggers() == QTableWidget.EditTrigger.NoEditTriggers
        assert none is (not editable), status
