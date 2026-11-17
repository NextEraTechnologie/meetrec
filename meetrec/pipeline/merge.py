"""Fusion des deux pistes transcrites en une seule transcription avec locuteurs."""
from __future__ import annotations

import re
from typing import Sequence

from .diarize import Turn
from .transcribe.base import Segment

_WORD = re.compile(r"\w+", re.UNICODE)


def _tokens(text: str) -> list[str]:
    return _WORD.findall(text.lower())


def _overlap(a_start: float, a_end: float, b_start: float, b_end: float) -> float:
    return max(0.0, min(a_end, b_end) - max(a_start, b_start))


def _union_length(intervals: Sequence[tuple[float, float]]) -> float:
    """Durée totale couverte par des intervalles, sans compter deux fois les recouvrements."""
    total, end = 0.0, float("-inf")
    for a, b in sorted(intervals):
        if b <= end:
            continue
        total += b - max(a, end)
        end = b
    return total


def assign_speakers(segments: Sequence[Segment], turns: Sequence[Turn], track: str) -> None:
    """Attribue à chaque segment le locuteur dont le tour de parole le recouvre le plus."""
    for seg in segments:
        seg.track = track
        best, best_ov = None, 0.0
        for t in turns:
            ov = _overlap(seg.start, seg.end, t.start, t.end)
            if ov > best_ov:
                best, best_ov = t, ov
        if best is None and turns:
            mid = (seg.start + seg.end) / 2
            best = min(turns, key=lambda t: min(abs(t.start - mid), abs(t.end - mid)))
        seg.speaker = f"{track}:{best.speaker if best else 0}"


def dedupe_echo(mic: Sequence[Segment], system: Sequence[Segment], slack: float = 2.0,
                min_overlap: float = 0.5, min_similarity: float = 0.6) -> list[Segment]:
    """Retire de la piste micro les segments qui ne sont que l'écho des haut-parleurs.

    Un segment micro est un écho s'il recouvre dans le temps des segments de la
    piste PC et que la plupart de ses mots s'y retrouvent.
    """
    kept = []
    for m in mic:
        duration = max(m.end - m.start, 1e-6)
        # `slack` ne sert qu'à réunir les mots proches : les deux pistes sont découpées différemment
        near = [s for s in system if _overlap(m.start - slack, m.end + slack, s.start, s.end) > 0]
        covered = _union_length([(max(m.start, s.start), min(m.end, s.end)) for s in near if _overlap(m.start, m.end, s.start, s.end) > 0])
        words = _tokens(m.text)
        if near and words and covered / duration >= min_overlap:
            pool = set()
            for s in near:
                pool.update(_tokens(s.text))
            similarity = sum(1 for w in words if w in pool) / len(words)
            if similarity >= min_similarity:
                continue
        kept.append(m)
    return kept


def merge_tracks(mic: Sequence[Segment], system: Sequence[Segment]) -> tuple[list[Segment], dict[str, str]]:
    """Renvoie (segments triés, noms de locuteurs par défaut)."""
    mic = dedupe_echo(mic, system)
    segments = sorted([*mic, *system], key=lambda s: (s.start, s.end))
    speakers: dict[str, str] = {}
    for track, single, multiple in (("mic", "Moi", "Locuteur"), ("sys", "Interlocuteur", "Interlocuteur")):
        keys = []
        for s in segments:
            if s.track == track and s.speaker not in keys:
                keys.append(s.speaker)
        if len(keys) == 1:
            speakers[keys[0]] = single
        else:
            for i, key in enumerate(keys, 1):
                speakers[key] = f"{multiple} {i}"
    return segments, speakers


DEFAULT_NAME = re.compile(r"^(Moi|Interlocuteur|Locuteur)( \d+)?$")


def is_default_name(name: str) -> bool:
    return bool(DEFAULT_NAME.match(name.strip()))


def typed_names(old_names: dict[str, str], recognized_by_key: dict[str, str]) -> dict[str, str]:
    """Retire des anciens noms ceux que la reconnaissance automatique avait posés au traitement précédent.

    Seuls les noms réellement saisis par l'utilisateur doivent être reportés d'un traitement à l'autre.
    `recognized_by_key` : {clé : nom reconnu automatiquement, ou ''}.
    """
    return {
        k: n for k, n in old_names.items()
        if not (recognized_by_key.get(k) and recognized_by_key[k].casefold() == n.casefold())
    }


def resolve_names(defaults: dict[str, str], voices: dict, old_names: dict[str, str], old_voices: dict,
                  known: list, merge_threshold: float, match_threshold: float,
                  recognize: bool = True) -> tuple[dict[str, str], dict[str, str]]:
    """Nom définitif de chaque locuteur. Renvoie (noms, {clé : nom reconnu automatiquement}).

    Par ordre de priorité :
    1. un nom saisi par l'utilisateur lors d'un traitement précédent de la même réunion, retrouvé
       par ressemblance de voix (les numéros de locuteur changent d'un traitement à l'autre) ;
    2. une voix mémorisée reconnue ;
    3. le nom automatique (« Moi », « Locuteur 2 »…).
    `voices` / `old_voices` : {clé : empreinte} ; `known` : [(nom, empreinte)] des voix mémorisées.
    """
    from .diarize import match_voices

    custom = {k: n for k, n in old_names.items() if not is_default_name(n)}
    carried: dict[str, str] = {}
    if not voices:  # pas d'empreintes (séparation des voix désactivée) : on se fie aux clés
        carried = {k: custom[k] for k in defaults if k in custom}
    elif old_voices:
        # Appariement un pour un sur les anciennes clés (et non sur les noms) : deux anciens
        # locuteurs portant le même nom le gardent tous les deux. Sans empreintes, rien n'est
        # reporté par clé : les numéros de locuteur changent d'un traitement à l'autre.
        matched = match_voices(voices, [(k, old_voices[k]) for k in custom if k in old_voices], merge_threshold)
        carried = {key: custom[old_key] for key, old_key in matched.items()}
    recognized: dict[str, str] = {}
    if recognize and known:
        taken = {n.casefold() for n in carried.values()}
        recognized = match_voices(
            {k: v for k, v in voices.items() if k in defaults and k not in carried},
            [(name, emb) for name, emb in known if name.casefold() not in taken],
            match_threshold,
        )
    names = {**defaults, **recognized, **{k: v for k, v in carried.items() if k in defaults}}
    return names, recognized


def speaking_time(rows: Sequence[dict]) -> list[dict]:
    """Temps de parole par locuteur, du plus bavard au moins bavard.

    rows : segments affichables (start, end, speaker = nom). Renvoie des dicts
    speaker / seconds / share (part du temps de parole total) / turns (nombre d'interventions).
    """
    totals: dict[str, float] = {}
    for r in rows:
        totals[r["speaker"]] = totals.get(r["speaker"], 0.0) + max(0.0, r["end"] - r["start"])
    turns: dict[str, int] = {}
    for p in paragraphs(rows):
        turns[p["speaker"]] = turns.get(p["speaker"], 0) + 1
    whole = sum(totals.values()) or 1.0
    return sorted(
        (dict(speaker=name, seconds=sec, share=sec / whole, turns=turns.get(name, 0)) for name, sec in totals.items()),
        key=lambda d: d["seconds"], reverse=True,
    )


def paragraphs(rows: Sequence[dict], max_gap: float = 2.0) -> list[dict]:
    """Regroupe les segments consécutifs d'un même locuteur. rows : dicts start/end/speaker/text."""
    out: list[dict] = []
    for r in rows:
        if out and out[-1]["speaker"] == r["speaker"] and r["start"] - out[-1]["end"] <= max_gap:
            out[-1]["text"] += " " + r["text"]
            out[-1]["end"] = r["end"]
        else:
            out.append(dict(start=r["start"], end=r["end"], speaker=r["speaker"], text=r["text"]))
    return out
