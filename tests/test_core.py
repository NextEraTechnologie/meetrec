from pathlib import Path

import numpy as np

from meetrec.audio import MIC_PCM, RATE, SYS_PCM
from meetrec.audio.encode import encode_folder, load_tracks
from meetrec.export import build_markdown, export_meeting
from meetrec.pipeline.diarize import Turn
from meetrec.pipeline.merge import assign_speakers, dedupe_echo, merge_tracks, paragraphs
from meetrec.pipeline.summarize.base import summarize_meeting, translate_to_french
from meetrec.pipeline.transcribe.local_whisper import choose_language, parse_languages
from meetrec.pipeline.transcribe.base import Segment, is_arabic, is_silent
from meetrec.platform.hotkeys import MOD_ALT, MOD_CONTROL, parse_hotkey
from meetrec.store.db import Store


def test_parse_hotkey():
    assert parse_hotkey("Ctrl+Alt+R") == (MOD_CONTROL | MOD_ALT, ord("R"))
    assert parse_hotkey("ctrl + f9") == (MOD_CONTROL, 0x78)
    assert parse_hotkey("R") is None          # pas de modificateur
    assert parse_hotkey("Ctrl+Alt") is None   # pas de touche
    assert parse_hotkey("Ctrl+Truc") is None


def test_is_arabic_and_silent():
    assert is_arabic("واش كاين شي جديد")
    assert not is_arabic("Bonjour tout le monde")
    assert not is_arabic("123 !!")
    assert is_silent(np.zeros(1000, dtype=np.float32))
    assert not is_silent(np.full(1000, 0.1, dtype=np.float32))


def test_assign_speakers_by_overlap():
    segs = [Segment(0, 2, "a"), Segment(5, 7, "b"), Segment(20, 21, "c")]
    turns = [Turn(0, 3, 0), Turn(4, 8, 1)]
    assign_speakers(segs, turns, "sys")
    assert [s.speaker for s in segs] == ["sys:0", "sys:1", "sys:1"]  # le dernier : tour le plus proche
    lone = [Segment(0, 1, "x")]
    assign_speakers(lone, [], "mic")
    assert lone[0].speaker == "mic:0" and lone[0].track == "mic"


def test_dedupe_echo_drops_only_echo():
    system = [Segment(10, 14, "On valide le budget pour le trimestre prochain", track="sys")]
    mic = [
        Segment(10.4, 14.3, "on valide le budget pour le trimestre", track="mic"),   # écho
        Segment(10.5, 13.0, "Oui je suis d'accord avec ça", track="mic"),            # vraie réponse simultanée
        Segment(30, 32, "On valide le budget", track="mic"),                         # mêmes mots, autre moment
    ]
    kept = dedupe_echo(mic, system)
    assert [k.text for k in kept] == ["Oui je suis d'accord avec ça", "On valide le budget"]


def test_merge_tracks_names():
    mic = [Segment(0, 1, "bonjour", track="mic", speaker="mic:0")]
    system = [Segment(2, 3, "salut", track="sys", speaker="sys:1"), Segment(4, 5, "ça va", track="sys", speaker="sys:0")]
    segments, speakers = merge_tracks(mic, system)
    assert [s.text for s in segments] == ["bonjour", "salut", "ça va"]
    assert speakers == {"mic:0": "Moi", "sys:1": "Interlocuteur 1", "sys:0": "Interlocuteur 2"}
    # Présentiel : plusieurs voix sur le micro
    mic2 = [Segment(0, 1, "a", track="mic", speaker="mic:0"), Segment(2, 3, "b", track="mic", speaker="mic:1")]
    assert merge_tracks(mic2, [])[1] == {"mic:0": "Locuteur 1", "mic:1": "Locuteur 2"}


def test_paragraphs_grouping():
    rows = [
        dict(start=0, end=1, speaker="A", text="un"),
        dict(start=1.5, end=2, speaker="A", text="deux"),
        dict(start=10, end=11, speaker="A", text="trois"),
        dict(start=11, end=12, speaker="B", text="quatre"),
    ]
    assert [p["text"] for p in paragraphs(rows)] == ["un deux", "trois", "quatre"]


class FakeLLM:
    name = "fake"

    def __init__(self, answer):
        self.answer = answer
        self.calls = []

    def complete(self, system, user):
        self.calls.append((system, user))
        return self.answer


def test_translate_arabic_parses_only_requested_lines():
    rows = [
        dict(id=101, start=0, speaker="mic:0", text="Bonjour", lang=""),
        dict(id=102, start=1, speaker="mic:0", text="واش كاين شي جديد", lang="ar"),
        dict(id=103, start=2, speaker="sys:0", text="Oui", lang=""),
    ]
    llm = FakeLLM("Voici :\n1\tEst-ce qu'il y a du nouveau ?\n0\tintrus\n2: intrus aussi")
    assert translate_to_french(llm, rows, {"mic:0": "Moi"}) == {102: "Est-ce qu'il y a du nouveau ?"}
    assert "*1\tMoi : واش" in llm.calls[0][1]
    assert translate_to_french(FakeLLM(""), rows[:1], {}) == {}
    # Avec l'anglais à traduire aussi, seules les lignes des langues demandées sont retenues
    rows[2] = dict(id=103, start=2, speaker="sys:0", text="Sounds good", lang="en")
    both = translate_to_french(FakeLLM("1\tQuoi de neuf ?\n2\tÇa me va"), rows, {}, langs=("ar", "en"))
    assert both == {102: "Quoi de neuf ?", 103: "Ça me va"}


def test_language_choice():
    assert parse_languages("fr, EN ;ar,fr") == ["fr", "en", "ar"]
    assert parse_languages("") == ["fr"]
    # Scores relevés sur un vrai passage en anglais que Whisper détectait à tort comme de l'arabe
    assert choose_language({"ar": -0.82, "en": -0.38, "fr": -0.48}) == "en"
    assert choose_language({"fr": -1.38, "en": -1.38, "ar": -0.89}) == "ar"


def test_cut_at_quiet_points_prefers_gaps_between_words():
    from meetrec.pipeline.transcribe.local_whisper import cut_at_quiet_points

    rng = np.random.default_rng(0)
    audio = (rng.standard_normal(RATE * 9) * 0.2).astype(np.float32)
    for gap in (2.2, 4.9, 7.1):  # creux de 120 ms, comme entre deux mots
        audio[int(gap * RATE) : int((gap + 0.12) * RATE)] = 0.0
    cuts = cut_at_quiet_points(audio)
    assert cuts[0] == 0 and cuts[-1] == len(audio)
    inner = [c / RATE for c in cuts[1:-1]]
    assert len(inner) == 3 and all(abs(c - g - 0.06) < 0.08 for c, g in zip(inner, (2.2, 4.9, 7.1)))
    lengths = np.diff(cuts) / RATE
    assert lengths.min() >= 1.5 and lengths.max() <= 3.5
    short = audio[: RATE * 3]
    assert cut_at_quiet_points(short) == [0, len(short)]  # trop court pour être découpé


def test_mixed_sentence_stretches():
    from meetrec.pipeline.transcribe.local_whisper import group_stretches, smooth_languages

    sure = float("inf")
    # fr | ar | en | en | fr : une phrase qui change trois fois de langue
    decisions = [("fr", sure), ("ar", 0.64), ("en", 0.13), ("en", 0.4), ("fr", sure)]
    languages = smooth_languages(decisions)
    assert languages == ["fr", "ar", "en", "en", "fr"]
    assert group_stretches([0, 10, 20, 30, 40, 50], languages) == [
        (0, 10, "fr"), (10, 20, "ar"), (20, 40, "en"), (40, 50, "fr")]
    # Une tranche décidée de justesse, coincée entre deux tranches françaises, est ramenée au français
    assert smooth_languages([("fr", sure), ("en", 0.03), ("fr", sure)]) == ["fr", "fr", "fr"]
    # … mais pas si la décision était nette : c'est un vrai mot ou groupe de mots dans une autre langue
    assert smooth_languages([("fr", sure), ("en", 0.5), ("fr", sure)]) == ["fr", "en", "fr"]


def test_long_meeting_is_summarized_in_parts():
    from meetrec.pipeline.summarize.base import split_text

    assert split_text("aaa\nbbb\nccc", 8) == ["aaa\nbbb", "ccc"]
    assert split_text("x" * 25, 10) == ["x" * 10, "x" * 10, "x" * 5]

    class SmallLLM(FakeLLM):
        max_prompt_chars = 4000

        def complete(self, system, user):
            self.calls.append((system, user))
            assert len(system) + len(user) <= self.max_prompt_chars
            return "## Résumé\nfinal" if "## Résumé" in system else "notes de la partie"

    llm = SmallLLM("")
    transcript = "\n".join(f"[00:{i:02d}] Moi : phrase numéro {i} de la réunion" for i in range(400))
    assert summarize_meeting(llm, "Longue réunion", transcript, []) == "## Résumé\nfinal"
    assert len(llm.calls) > 3 and "Notes détaillées" in llm.calls[-1][1]
    # La traduction respecte aussi la taille maximale d'une demande
    rows = [dict(id=i, start=i, speaker="mic:0", text="واش كاين شي جديد " * 20, lang="ar") for i in range(30)]
    tr = SmallLLM("")
    tr.complete = lambda system, user: (tr.calls.append(user), assert_small(system, user), "")[2]
    translate_to_french(tr, rows, {})
    assert len(tr.calls) > 1


def assert_small(system, user):
    assert len(system) + len(user) <= 4000


def test_join_close_segments():
    from meetrec.pipeline.transcribe.local_whisper import join_close_segments

    segs = [
        Segment(13.2, 15.0, "حيت حنا واحد البنكه", lang="ar"),
        Segment(15.1, 16.1, "الشعبيه", lang="ar"),              # simple respiration : même phrase
        Segment(17.5, 21.1, "and after that", lang="en"),        # autre langue
        Segment(21.3, 22.0, "we continue", lang="en"),
        Segment(25.0, 26.0, "later", lang="en"),                 # vraie pause
    ]
    joined = join_close_segments(segs)
    assert [(s.start, s.end, s.text) for s in joined] == [
        (13.2, 16.1, "حيت حنا واحد البنكه الشعبيه"),
        (17.5, 22.0, "and after that we continue"),
        (25.0, 26.0, "later"),
    ]
    # Deux personnes qui s'enchaînent sans pause ne sont pas réunies dans un même segment
    two = join_close_segments([
        Segment(0.0, 2.0, "tu as le fichier ?", track="mic", speaker="mic:1", lang="fr"),
        Segment(2.1, 3.0, "oui", track="mic", speaker="mic:2", lang="fr"),
        Segment(3.1, 4.0, "je te l'envoie", track="mic", speaker="mic:2", lang="fr"),
    ])
    assert [(s.speaker, s.track, s.text) for s in two] == [
        ("mic:1", "mic", "tu as le fichier ?"), ("mic:2", "mic", "oui je te l'envoie"),
    ]


def test_credit_lines_invented_by_whisper_are_recognised():
    from meetrec.pipeline.transcribe.base import is_credit_line

    for text in ("Sous-titrage Société Radio-Canada", " Sous-titrage ST' 501", "Sous-titres réalisés par la communauté d'Amara.org",
                 "Thank you for watching!", "Merci d'avoir regardé cette vidéo."):
        assert is_credit_line(text), text
    for text in ("Il faut ajouter le sous-titrage à la vidéo.", "Thank you.", "Merci, mon frère."):
        assert not is_credit_line(text), text


def test_store_and_exports(tmp_path: Path):
    store = Store(tmp_path / "db.sqlite")
    folder = tmp_path / "m1"
    mid = store.create_meeting("Point hebdo", "2026-11-13T14:30:00", str(folder))
    store.update_meeting(mid, duration=125.0, status="done", summary_md="## Résumé\nTout va bien.\n\n## Actions\n- **Yassine** — envoyer le devis")
    marker = store.add_marker(mid, 62.0)
    store.set_marker_text(marker, "Prix à revoir")
    store.replace_transcript(
        mid,
        [dict(start=0, end=2, speaker="mic:0", text="Bonjour", lang=""),
         dict(start=3, end=5, speaker="sys:0", text="واش كاين", lang="ar")],
        {"mic:0": "Moi", "sys:0": "Interlocuteur"},
    )
    seg_ar = [s for s in store.list_segments(mid) if s["lang"] == "ar"][0]
    store.set_translations({seg_ar["id"]: "Quoi de neuf ?"})
    store.rename_speaker(mid, "sys:0", "Karim")

    md = build_markdown(store, mid)
    assert md.startswith("# Point hebdo")
    assert "durée 02:05" in md and "Moi, Karim" in md
    assert "**[01:02]** Prix à revoir" in md
    assert "**[00:03] Karim :** Quoi de neuf ?" in md and "واش" not in md

    files = export_meeting(store, mid, folder)
    assert [f.name for f in files] == ["compte-rendu.md", "compte-rendu.docx"]
    from docx import Document

    text = "\n".join(p.text for p in Document(str(files[1])).paragraphs)
    assert "Point hebdo" in text and "Yassine — envoyer le devis" in text and "**" not in text

    store.replace_transcript(mid, [dict(start=0, end=1, speaker="mic:0", text="x")], {"mic:0": "Moi"})
    assert store.speakers(mid) == {"mic:0": "Moi"}
    assert [m["id"] for m in store.list_meetings("devis")] == [mid]
    assert store.list_meetings("introuvable") == []
    store.delete_meeting(mid)
    assert store.list_markers(mid) == [] and store.list_segments(mid) == []

    summary = summarize_meeting(FakeLLM("## Résumé\nok"), "T", "[00:00] Moi : x", [dict(t=5, text="")])
    assert summary == "## Résumé\nok"


def test_encode_roundtrip_keeps_channels(tmp_path: Path):
    t = np.arange(RATE * 2) / RATE
    tone = (np.sin(2 * np.pi * 440 * t) * 0.5 * 32767).astype("<i2")
    (tmp_path / MIC_PCM).write_bytes(tone.tobytes())
    (tmp_path / SYS_PCM).write_bytes(np.zeros(RATE, dtype="<i2").tobytes())  # piste plus courte
    out = encode_folder(tmp_path)
    assert out.exists() and not (tmp_path / MIC_PCM).exists()
    mic, system = load_tracks(tmp_path)
    assert abs(len(mic) - RATE * 2) < RATE * 0.1 and len(mic) == len(system)
    assert np.sqrt(np.mean(mic ** 2)) > 0.2      # le son reste à gauche (micro)
    assert np.sqrt(np.mean(system ** 2)) < 0.02  # la droite (PC) reste silencieuse


def test_dedupe_echo_keeps_reply_just_after_system_segment():
    # Le segment micro commence 0,6 s après la fin de la piste PC : ce n'est pas un écho (F4)
    system = [Segment(10.0, 12.0, "tu peux envoyer le rapport", track="sys")]
    mic = [Segment(12.6, 14.5, "oui je peux envoyer le rapport", track="mic")]
    assert dedupe_echo(mic, system) == mic
    # Deux segments PC qui se recouvrent ne comptent pas deux fois dans la couverture
    system = [Segment(0, 3, "on valide le budget", track="sys"), Segment(1, 4, "on valide le budget", track="sys")]
    half = [Segment(0, 9, "on valide le budget", track="mic")]
    assert dedupe_echo(half, system) == half  # 4 s couvertes sur 9 ; en les comptant deux fois : 6 s sur 9
    assert dedupe_echo([Segment(0, 4, "on valide le budget", track="mic")], system) == []


def test_split_text_keeps_order_around_giant_line():
    from meetrec.pipeline.summarize.base import split_text

    giant = "G" * 25
    assert split_text(f"A\nB\n{giant}", 10) == ["A\nB", "G" * 10, "G" * 10, "G" * 5]


class _SmallLLM(FakeLLM):
    max_prompt_chars = 4000

    def complete(self, system, user):
        self.calls.append((system, user))
        assert len(system) + len(user) <= self.max_prompt_chars
        return self.answer


def test_summary_stops_when_notes_do_not_shrink():
    from meetrec.pipeline.summarize.base import LLMError, SUMMARY_SYSTEM

    llm = _SmallLLM("n" * 3500)  # les notes sont plus longues que la partie qu'elles résument
    transcript = "\n".join(f"[00:{i:02d}] Moi : phrase numéro {i} de la réunion" for i in range(400))
    try:
        summarize_meeting(llm, "Longue réunion", transcript, [])
    except LLMError as exc:
        assert "trop longue" in str(exc)
    else:
        raise AssertionError("LLMError attendue")
    assert all(system != SUMMARY_SYSTEM for system, _ in llm.calls)  # pas de synthèse finale
    parts = len(llm.calls)
    assert parts < 20  # une seule passe de notes


def test_long_meeting_always_fits_when_llm_follows_the_target_length():
    import re

    class Obedient(_SmallLLM):
        def complete(self, system, user):
            self.calls.append((system, user))
            assert len(system) + len(user) <= self.max_prompt_chars
            if "## Résumé" in system:
                return "## Résumé\nfinal"
            wanted = int(re.search(r"ne doivent pas dépasser (\d+) caractères", user).group(1))
            return "n" * wanted

    llm = Obedient("")
    transcript = "\n".join(f"[{i // 60:02d}:{i % 60:02d}] Locuteur 1 : phrase numéro {i} de la réunion" for i in range(6000))
    assert summarize_meeting(llm, "Très longue réunion", transcript, []) == "## Résumé\nfinal"


def test_condense_transcript_drops_empty_speech():
    from meetrec.pipeline.summarize.base import condense_transcript

    text = ("[00:01] Locuteur 1 : [inaudible]\n[00:02] Locuteur 2 : Oui.\n"
            "[00:03] Locuteur 1 : On valide [inaudible] le budget demain.\nligne libre")
    assert condense_transcript(text) == "[00:03] Locuteur 1 : On valide le budget demain.\nligne libre"


def test_email_message_has_summary_and_attachments(tmp_path):
    from meetrec.export.mail import MailError, build_message, send_report

    doc = tmp_path / "compte-rendu.docx"
    doc.write_bytes(b"PK")
    msg = build_message("moi@gmail.com", "Compte rendu — X", "## Résumé\nok", [doc, tmp_path / "absent.md"])
    assert msg["To"] == msg["From"] == "moi@gmail.com"
    assert "Résumé" in msg.get_body().get_content()
    assert [p.get_filename() for p in msg.iter_attachments()] == ["compte-rendu.docx"]
    for address, password in (("", "x"), ("moi@gmail.com", "")):
        try:
            send_report(address, password, "s", "b", [])
        except MailError:
            pass
        else:
            raise AssertionError("MailError attendue")


def test_normalize_level_boosts_quiet_speech_only():
    from meetrec.pipeline.transcribe.base import normalize_level

    rng = np.random.default_rng(1)
    quiet = (rng.standard_normal(RATE * 3) * 0.02).astype(np.float32)
    boosted = normalize_level(quiet)
    assert 0.08 < float(np.sqrt(np.mean(boosted[np.abs(boosted) > 0.004] ** 2))) < 0.2
    assert float(np.abs(boosted).max()) <= 0.99
    loud = (rng.standard_normal(RATE * 3) * 0.2).astype(np.float32)
    assert normalize_level(loud) is loud  # déjà assez fort : inchangé
    silence = np.zeros(RATE, dtype=np.float32)
    assert normalize_level(silence) is silence


def test_processing_percent_follows_stages_and_never_goes_back():
    from meetrec.pipeline.job import percent_of

    p = percent_of("Compression de l'audio…")
    p = percent_of("Transcription (micro) : 50 %", p)
    assert 18 <= p <= 22
    p = percent_of("Transcription (micro) : 10 %", p)  # ne recule pas
    assert 18 <= p <= 22
    p = percent_of("Transcription (son du PC) : 100 %", p)
    assert p == 70
    p = percent_of("Rédaction du compte rendu…", p)
    assert p == 88 and percent_of("Export…", p) == 97 and percent_of("message inconnu", 97) == 97
    assert percent_of("Transcription (micro) : 100 %") <= 99


def test_screens_are_read_once_and_cleaned_up(tmp_path):
    from meetrec.pipeline import screens
    from meetrec.pipeline.summarize.base import LLMError

    shots = tmp_path / screens.SCREENS_DIR
    shots.mkdir()
    for t in (5, 65, 125):
        (shots / f"{t:06d}.jpg").write_bytes(b"x")

    class Vision:
        def __init__(self):
            self.calls = []

        def describe_image(self, prompt, image):
            self.calls.append(image.name)
            return {"000005.jpg": "RIEN", "000065.jpg": "Kanban : À faire — Paul : recette"}.get(image.name, "RIEN.")

    llm = Vision()
    notes = screens.read_screens(tmp_path, llm)
    assert notes == "[01:05] Kanban : À faire — Paul : recette" and len(llm.calls) == 3
    screens.cleanup(tmp_path)
    assert not screens.list_images(tmp_path)
    again = Vision()
    assert screens.read_screens(tmp_path, again) == notes and again.calls == []  # lu une seule fois
    try:
        screens.read_screens(tmp_path, FakeLLM(""))
    except LLMError:
        pass
    else:
        raise AssertionError("LLMError attendue : ce moteur ne lit pas les images")
    assert screens.pick_evenly(list(range(100)), 5) == [0, 25, 50, 74, 99] or len(screens.pick_evenly(list(range(100)), 5)) == 5


def test_screen_change_detection():
    from meetrec.screen import screen_changed

    a = np.zeros((36, 64), dtype=np.float32)
    b = a.copy()
    b[:, :20] = 1.0  # une diapositive s'affiche
    assert screen_changed(None, a) and screen_changed(a, b) and not screen_changed(a, a + 0.005)


def test_summary_includes_screen_context():
    llm = _SmallLLM("## Résumé\nok")
    summarize_meeting(llm, "T", "[00:00] Moi : bonjour", [], "[01:05] Kanban : Paul — recette")
    assert "Kanban : Paul — recette" in llm.calls[-1][1]


def test_summary_limits_passes_to_three():
    from meetrec.pipeline.summarize.base import LLMError, NOTES_SYSTEM

    class Shrinking(_SmallLLM):
        def complete(self, system, user):
            self.calls.append((system, user))
            return user[-(len(user) * 9 // 10):]  # raccourcit un peu, jamais assez

    llm = Shrinking("")
    transcript = "\n".join(f"[00:{i:02d}] Moi : phrase numéro {i} de la réunion" for i in range(400))
    try:
        summarize_meeting(llm, "T", transcript, [])
    except LLMError:
        pass
    else:
        raise AssertionError("LLMError attendue")
    assert all(s == NOTES_SYSTEM for s, _ in llm.calls)
    assert len(llm.calls) < 40  # 3 passes au plus : sans plafond, plus d'une centaine d'appels


def test_summary_caps_markers_block():
    llm = _SmallLLM("## Résumé\nok")
    markers = [dict(t=i, text="point important numéro %d" % i) for i in range(2000)]
    assert summarize_meeting(llm, "Réunion", "[00:00] Moi : bonjour", markers) == "## Résumé\nok"
    user = llm.calls[-1][1]
    assert "marqueurs suivants omis" in user and "[00:00] point important numéro 0" in user
    assert "point important numéro 1999" not in user


def test_translate_delivers_each_batch_even_if_llm_fails_later():
    from meetrec.pipeline.summarize.base import LLMError

    class FailsSecond(_SmallLLM):
        def complete(self, system, user):
            self.calls.append((system, user))
            if len(self.calls) == 2:
                raise LLMError("quota")
            return "\n".join(f"{l[1:].split(chr(9))[0]}\ttraduit" for l in user.splitlines() if l.startswith("*"))

    rows = [dict(id=i + 100, start=i, speaker="mic:0", text="واش كاين شي جديد " * 20, lang="ar") for i in range(30)]
    delivered: list[dict] = []
    try:
        translate_to_french(FailsSecond(""), rows, {}, on_batch=delivered.append)
    except LLMError:
        pass
    else:
        raise AssertionError("LLMError attendue")
    assert len(delivered) == 1 and delivered[0] and all(v == "traduit" for v in delivered[0].values())

