"""Correction de la transcription avant le compte rendu.

Whisper se trompe surtout sur les noms propres, les sigles, les termes techniques et les chiffres.
Le contexte de la réunion (participants du calendrier, texte lu sur les captures d'écran) permet de les
retrouver. Le modèle ne renvoie que les lignes à changer, et chaque changement est vérifié : une
« correction » qui réécrit la phrase est refusée, le texte d'origine reste.
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher
from typing import Callable, Sequence

from .summarize.base import LLM, _batches, _prompt_budget

CORRECT_SYSTEM = """Tu corriges la transcription automatique d'une réunion professionnelle (reconnaissance vocale).
Les erreurs sont surtout : noms de personnes, d'entreprises et de produits, sigles, termes techniques, chiffres, \
et mots français ou anglais déformés. Seules les lignes marquées d'une étoile sont à corriger ; les autres donnent \
le contexte.

Le contexte de la réunion, ci-dessous, fait foi pour l'orthographe des noms, des sigles et des chiffres.

Règles strictes :
- ne corrige que ce qui est manifestement faux d'après le contexte ou le sens de la phrase ;
- ne reformule pas, n'ajoute rien, ne supprime rien, ne traduis pas, garde la langue de chaque ligne ;
- en cas de doute, laisse la ligne telle quelle.

Réponds uniquement avec les lignes modifiées, une par ligne, au format exact :
numéro<TAB>texte complet corrigé
N'écris rien pour les lignes inchangées, et n'ajoute ni introduction ni commentaire. S'il n'y a rien à corriger, \
réponds seulement : RIEN"""

MAX_CONTEXT = 8000


def build_context(participants: Sequence[str], screen_notes: str, title: str = "") -> str:
    parts = []
    if title:
        parts.append(f"Titre de la réunion : {title}")
    if participants:
        parts.append("Participants (calendrier) : " + ", ".join(participants))
    if screen_notes.strip():
        notes = screen_notes.strip()
        if len(notes) > MAX_CONTEXT:
            notes = notes[:MAX_CONTEXT] + "\n(… suite omise)"
        parts.append("Texte lu à l'écran pendant la réunion (diapositives, tableaux partagés) :\n" + notes)
    return "\n\n".join(parts)


def acceptable(original: str, corrected: str) -> bool:
    """Un changement légitime reste proche de l'original : mêmes mots, quelques-uns remplacés."""
    original, corrected = original.strip(), corrected.strip()
    if not corrected or corrected == original or "[inaudible]" in corrected:
        return False
    if not 0.7 <= len(corrected) / max(1, len(original)) <= 1.4:
        return False
    return SequenceMatcher(None, original.casefold(), corrected.casefold()).ratio() >= 0.6


def correct_segments(llm: LLM, rows: Sequence[dict], speakers: dict[str, str], context: str,
                     on_batch: Callable[[dict[int, str]], None] | None = None) -> dict[int, str]:
    """rows : segments (id, speaker, text, lang). Renvoie {id du segment : texte corrigé}.

    Les passages en darija ne sont pas corrigés ici (ils sont traduits ailleurs) ; ils servent de contexte.
    """
    targets = [i for i, r in enumerate(rows) if r["lang"] != "ar" and len(r["text"].strip()) >= 12]
    system = f"{CORRECT_SYSTEM}\n\n=== Contexte de la réunion ===\n{context}"
    result: dict[int, str] = {}
    for wanted, lines in _batches(rows, targets, speakers, _prompt_budget(llm, system), max_targets=200):
        answer = llm.complete(system, "Transcription (les lignes à corriger sont étoilées) :\n\n" + "\n".join(lines))
        batch: dict[int, str] = {}
        for line in answer.splitlines():
            m = re.match(r"^\s*\*?\s*(\d+)\s*(?:\t|[:\-–—|]\s?|\s{2,})\s*(.+?)\s*$", line)
            if not m or int(m.group(1)) not in wanted:
                continue
            row = rows[int(m.group(1))]
            text = m.group(2).strip()
            prefix = f"{speakers.get(row['speaker'], row['speaker'])} : "
            if text.startswith(prefix):  # le modèle a recopié le nom du locuteur
                text = text[len(prefix):]
            if acceptable(row["text"], text):
                batch[int(row["id"])] = text
        result.update(batch)
        if on_batch is not None and batch:
            on_batch(batch)
    return result
