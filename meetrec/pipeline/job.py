"""Traitement d'une réunion en arrière-plan : compression → transcription → locuteurs → compte rendu → exports."""
from __future__ import annotations

import traceback
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QThread, Signal

from ..audio.encode import encode_folder, load_tracks
from ..config import VOICES_DB, Settings
from ..store.db import Store
from ..store.voices import VoiceStore
from .transcribe.base import is_silent, normalize_level

Report = Callable[[str], None]


def percent_of(message: str, current: int = 0) -> int:
    """Avancement global (0-100) d'après le message d'étape du traitement ; ne recule jamais.

    Répartition : audio 0-4, transcription du micro 4-37 puis du son du PC 37-70, voix 70-78,
    traduction 80, compte rendu 88, export 97, envoi de l'e-mail 99.
    """
    import re

    m = re.match(r"Transcription \((micro|son du PC)\) : (\d+) %", message)
    if m:
        base, span = (4, 33) if m.group(1) == "micro" else (37, 33)
        value = base + span * int(m.group(2)) / 100
    else:
        steps = (("Compression", 1), ("Chargement", 3), ("Analyse des voix", 72), ("Traduction", 80), ("Lecture des captures", 84),
                 ("Correction", 86), ("Rédaction", 88), ("Export", 97), ("Envoi", 99))
        value = next((v for prefix, v in steps if message.startswith(prefix)), current)
    return max(current, min(99, int(value)))


def transcribe_meeting(meeting_id: int, settings: Settings, store: Store, report: Report,
                       voices_store: VoiceStore | None = None) -> str:
    """Transcrit et sépare les voix. Renvoie un avertissement éventuel (GPU saturé…), vide sinon."""
    from .merge import assign_speakers, merge_tracks, resolve_names, typed_names
    from .transcribe import make_transcriber
    from .transcribe.local_whisper import join_close_segments

    voices_store = voices_store or VoiceStore(VOICES_DB)

    folder = Path(store.get_meeting(meeting_id)["folder"])
    report("Chargement de l'audio…")
    tracks = dict(zip(("mic", "sys"), load_tracks(folder)))
    labels = {"mic": "micro", "sys": "son du PC"}
    transcriber = make_transcriber(settings)
    results = {"mic": [], "sys": []}
    try:
        for track, audio in tracks.items():
            if is_silent(audio):
                continue
            last = [-1]

            def on_progress(fraction: float, track=track, last=last) -> None:
                pct = int(fraction * 100)
                if pct != last[0]:
                    last[0] = pct
                    report(f"Transcription ({labels[track]}) : {pct} %")

            report(f"Transcription ({labels[track]})…")
            # Micro lointain (réunion en salle) : amplifié pour la reconnaissance vocale seulement,
            # ce qui évite boucles et mots inventés sur les enregistrements faibles
            results[track] = transcriber.transcribe(normalize_level(audio), on_progress)
    finally:
        transcriber.close()
    notice = getattr(transcriber, "notice", "")
    if notice:
        report(notice)

    # Séparation des voix : regroupement fin, puis fusion des groupes de même empreinte vocale
    embeddings: dict[str, object] = {}
    model = ""
    embedder = None
    for track, segments in results.items():
        turns = []
        if segments and settings.diarize:
            from .diarize import VoiceEmbedder, diarize, refine

            report(f"Analyse des voix ({labels[track]})…")
            try:
                embedder = embedder or VoiceEmbedder()
                model = embedder.model
                turns = diarize(tracks[track], threshold=settings.voice_cluster_threshold)
                turns, voices = refine(tracks[track], turns, embedder, settings.voice_merge_threshold)
                embeddings.update({f"{track}:{speaker}": emb for speaker, emb in voices.items()})
            except Exception as exc:  # l'analyse des voix ne doit pas faire perdre la transcription
                report(f"Séparation des locuteurs indisponible : {exc}")
        assign_speakers(segments, turns, track)
        results[track] = join_close_segments(segments)

    segments, defaults = merge_tracks(results["mic"], results["sys"])
    embeddings = {key: emb for key, emb in embeddings.items() if key in defaults}

    # Noms : nom déjà saisi pour cette réunion > voix mémorisée reconnue > nom automatique
    previous = voices_store.meeting(str(folder))
    known = [(p.name, p.embedding) for p in voices_store.profiles(model)] if model else []
    # Un nom posé par la reconnaissance automatique au traitement précédent n'est pas un nom saisi
    old_names = typed_names(store.speakers(meeting_id), {key: name for key, (_e, _m, name) in previous.items()})
    names, recognized = resolve_names(
        defaults, embeddings, old_names,
        {key: emb for key, (emb, emb_model, _name) in previous.items() if emb_model == model},
        known, settings.voice_merge_threshold, settings.voice_match_threshold, settings.voice_recognition,
    )
    store.replace_transcript(
        meeting_id,
        [dict(start=s.start, end=s.end, speaker=s.speaker, text=s.text, lang=s.lang) for s in segments],
        names,
    )
    voices_store.save_meeting(str(folder), model, embeddings, recognized)
    store.update_meeting(meeting_id, engine=transcriber.name)
    return notice


def summarize(meeting_id: int, settings: Settings, store: Store, report: Report) -> str:
    """Traduit en français puis rédige le compte rendu. Renvoie un avertissement éventuel (chaîne vide sinon).

    Sans LLM utilisable, la traduction se rabat sur le modèle local s'il est installé.
    """
    from .. import context
    from ..config import SECRET_CALENDAR, get_secret
    from ..export.document import transcript_text
    from . import screens, translate_local
    from .correct import build_context, correct_segments
    from .summarize import LLMError, make_llm, summarize_meeting, translate_to_french

    rows = [dict(r) for r in store.list_segments(meeting_id)]
    if not rows:
        return ""
    warning = ""
    llm = None
    try:
        llm = make_llm(settings)
    except LLMError as exc:
        warning = str(exc)

    # 1. Traduction en français des passages en darija (et en anglais si demandé)
    langs = ("ar", "en") if settings.translate_english else ("ar",)
    if any(r["lang"] in langs for r in rows):
        translated = False
        saved: set[int] = set()  # segments déjà traduits et enregistrés, même si le LLM s'interrompt ensuite
        if llm is not None:
            report("Traduction en français…")

            def save_batch(batch: dict[int, str]) -> None:
                store.set_translations(batch)
                saved.update(batch)

            try:
                translate_to_french(llm, rows, store.speakers(meeting_id), langs, on_batch=save_batch)
                translated = True
            except LLMError as exc:
                warning = str(exc)
        if not translated:
            if translate_local.available():
                report("Traduction en français (modèle local)…")
                translator = translate_local.LocalTranslator()
                result: dict[int, str] = {}
                for lang in langs:
                    # seules les lignes encore sans traduction partent vers le traducteur local
                    todo = [r for r in rows if r["lang"] == lang and int(r["id"]) not in saved]
                    if todo:
                        for r, fr in zip(todo, translator.translate([r["text"] for r in todo], lang)):
                            if fr:
                                result[int(r["id"])] = fr
                store.set_translations(result)
            else:
                warning = (warning + " " if warning else "") + "Traduction en français impossible : ni LLM ni modèle local."

    # 2. Contexte affiché à l'écran (captures prises pendant la réunion), puis compte rendu
    screen_notes = ""
    folder = Path(store.get_meeting(meeting_id)["folder"])
    if llm is not None and (screens.list_images(folder) or (folder / screens.SCREENS_DIR / screens.NOTES_FILE).exists()):
        report("Lecture des captures d'écran…")
        try:
            screen_notes = screens.read_screens(folder, llm, report)
            if screen_notes:
                (folder / "ecran.md").write_text("# Contenu affiché à l'écran\n\n" + screen_notes, encoding="utf-8")
            if not settings.screen_keep_images:
                screens.cleanup(folder)
        except LLMError as exc:
            warning = (warning + " " if warning else "") + f"Captures d'écran non lues : {exc}"

    # 3. Titre et participants (calendrier, fenêtre de visio), puis correction de la transcription
    meeting = store.get_meeting(meeting_id)
    info = context.gather(folder, meeting["started_at"], get_secret(SECRET_CALENDAR), (settings.email_address,))
    found_title = context.context_title(info)
    if found_title and context.DEFAULT_TITLE.match(meeting["title"]):
        store.update_meeting(meeting_id, title=found_title)
    participants = info.get("participants", [])
    if llm is not None and settings.correct_transcript and (participants or screen_notes.strip()):
        report("Correction de la transcription…")
        try:
            title = store.get_meeting(meeting_id)["title"]
            correct_segments(llm, [dict(r) for r in store.list_segments(meeting_id)], store.speakers(meeting_id),
                             build_context(participants, screen_notes, title), on_batch=store.set_corrections)
        except LLMError as exc:
            warning = (warning + " " if warning else "") + f"Correction de la transcription impossible : {exc}"

    if llm is not None:
        report("Rédaction du compte rendu…")
        try:
            meeting = store.get_meeting(meeting_id)
            summary = summarize_meeting(llm, meeting["title"], transcript_text(store, meeting_id),
                                        [dict(m) for m in store.list_markers(meeting_id)], screen_notes, participants)
            store.update_meeting(meeting_id, summary_md=summary)
        except LLMError as exc:
            warning = str(exc)
    return warning


def email_report(meeting_id: int, settings: Settings, store: Store, files: list[Path]) -> str:
    """Envoie le compte rendu par Gmail. Renvoie un avertissement (chaîne vide si l'envoi a réussi)."""
    from ..config import SECRET_GMAIL, get_secret
    from ..export import build_markdown
    from ..export.mail import MailError, send_report

    meeting = store.get_meeting(meeting_id)
    try:
        send_report(settings.email_address, get_secret(SECRET_GMAIL), f"Compte rendu — {meeting['title']}",
                    build_markdown(store, meeting_id), files)
    except MailError as exc:
        return str(exc)
    return ""


def process_meeting(meeting_id: int, settings: Settings, store: Store, report: Report, summary_only: bool = False,
                    voices_store: VoiceStore | None = None) -> str:
    """Chaîne complète. Renvoie un avertissement non bloquant (compte rendu impossible, etc.)."""
    from ..export import export_meeting

    meeting = store.get_meeting(meeting_id)
    folder = Path(meeting["folder"])
    store.update_meeting(meeting_id, status="processing", error="")
    report("Compression de l'audio…")
    encode_folder(folder)
    notice = ""
    if not summary_only:
        notice = transcribe_meeting(meeting_id, settings, store, report, voices_store)
    warning = " ".join(w for w in (notice, summarize(meeting_id, settings, store, report)) if w)
    report("Export…")
    files = export_meeting(store, meeting_id, folder, md=settings.export_md, docx=settings.export_docx)
    if settings.email_enabled:
        report("Envoi du compte rendu par e-mail…")
        mail_warning = email_report(meeting_id, settings, store, files)
        warning = " ".join(w for w in (warning, mail_warning) if w)
    store.update_meeting(meeting_id, status="done", error=warning)
    return warning


class ProcessingJob(QThread):
    progress = Signal(str)
    done = Signal(int, str)  # id de la réunion, message d'erreur (vide si tout va bien)

    def __init__(self, meeting_id: int, settings: Settings, store: Store, summary_only: bool = False, parent=None):
        super().__init__(parent)
        self.meeting_id = meeting_id
        self.settings = settings
        self.store = store
        self.summary_only = summary_only

    def run(self) -> None:
        try:
            warning = process_meeting(self.meeting_id, self.settings, self.store, self.progress.emit, self.summary_only)
            self.done.emit(self.meeting_id, warning)
        except Exception as exc:
            traceback.print_exc()
            self.store.update_meeting(self.meeting_id, status="error", error=str(exc))
            self.done.emit(self.meeting_id, str(exc))
