"""Traduction du darija et rédaction du compte rendu, indépendamment du fournisseur de LLM."""
from __future__ import annotations

import re
from typing import Callable, Protocol, Sequence


class LLMError(RuntimeError):
    pass


class LLM(Protocol):
    name: str

    def complete(self, system: str, user: str) -> str: ...


def fmt_ts(seconds: float) -> str:
    s = int(seconds)
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60:02d}:{s % 60:02d}"


TRANSLATE_SYSTEM = """Tu traduis en français des passages d'une réunion professionnelle transcrits automatiquement.
Seules les lignes marquées d'une étoile sont à traduire. Celles en caractères arabes sont du darija marocain (parfois \
de l'arabe standard), écrit par un moteur de reconnaissance vocale : la transcription contient des erreurs \
phonétiques, et le darija mêle souvent des mots français ou anglais mal retranscrits. Appuie-toi sur le contexte des \
lignes voisines pour retrouver le sens. Les lignes étoilées en anglais sont à traduire fidèlement.

Réponds uniquement avec une ligne par passage étoilé, au format exact :
numéro<TAB>traduction française
N'ajoute rien d'autre : ni introduction, ni commentaire, ni ligne non étoilée. Si un passage est inintelligible, \
écris [inaudible] comme traduction."""

SUMMARY_SYSTEM = """Tu rédiges le compte rendu d'une réunion à partir de sa transcription automatique.
La transcription peut contenir des erreurs de reconnaissance vocale et des noms de locuteurs génériques \
(« Locuteur 1 », « Interlocuteur 2 ») : n'invente ni noms ni faits, et signale un point comme incertain plutôt que de \
le deviner. Les notes et marqueurs ont été posés par l'utilisateur pendant la réunion : ce sont les moments qu'il \
jugeait importants, accorde-leur une attention particulière.

Rédige en français, en Markdown, avec exactement ces sections :
## Résumé
Un paragraphe de quelques phrases : l'objet de la réunion et ce qu'il en ressort.
## Points abordés
Une liste à puces, un point par sujet, avec l'essentiel de ce qui a été dit.
## Décisions
Une liste à puces des décisions prises. Écris « Aucune décision explicite. » s'il n'y en a pas.
## Actions
Une liste à puces au format « **Responsable** — action (échéance si mentionnée) ». Écris « Aucune action identifiée. » \
s'il n'y en a pas.
## Questions ouvertes
Une liste à puces des points restés sans réponse, ou « Aucune. ».

Ne mets pas de titre de niveau 1 et n'ajoute aucun texte avant « ## Résumé »."""


def _prompt_budget(llm: LLM, system: str, default: int = 60000) -> int:
    """Nombre de caractères de données qu'une demande peut contenir pour ce moteur."""
    limit = getattr(llm, "max_prompt_chars", None) or default
    return max(2000, limit - len(system) - 600)


def _batches(rows: Sequence[dict], targets: list[int], speakers: dict[str, str], budget: int, context: int = 4,
             max_targets: int = 80):
    """Découpe les passages à traduire en lots : (indices voulus, lignes) dont le texte tient dans `budget`.

    Chaque lot contient aussi les lignes voisines non étoilées, qui donnent le contexte de la phrase.
    """
    def line(i: int, wanted: set[int]) -> str:
        r = rows[i]
        return f"{'*' if i in wanted else ' '}{i}\t{speakers.get(r['speaker'], r['speaker'])} : {r['text']}"

    start = 0
    while start < len(targets):
        end = start + 1
        while end < len(targets):
            wanted = set(targets[start : end + 1])
            lo, hi = max(0, targets[start] - context), min(len(rows), targets[end] + context + 1)
            if sum(len(line(i, wanted)) + 1 for i in range(lo, hi)) > budget or end - start >= max_targets:
                break
            end += 1
        wanted = set(targets[start:end])
        around = context
        while True:  # réduit le contexte si le lot dépasse la taille permise
            lo, hi = max(0, targets[start] - around), min(len(rows), targets[end - 1] + around + 1)
            lines = [line(i, wanted) for i in range(lo, hi)]
            if around == 0 or sum(len(text) + 1 for text in lines) <= budget:
                break
            around -= 1
        yield wanted, lines
        start = end


def translate_to_french(llm: LLM, rows: Sequence[dict], speakers: dict[str, str],
                        langs: Sequence[str] = ("ar",),
                        on_batch: Callable[[dict[int, str]], None] | None = None) -> dict[int, str]:
    """rows : segments (id, start, speaker, text, lang). Renvoie {id du segment : traduction française}.

    `on_batch` reçoit le résultat de chaque lot dès qu'il est traité : si le LLM échoue plus tard,
    les lots déjà traduits ne sont pas perdus.
    """
    targets = [i for i, r in enumerate(rows) if r["lang"] in langs]
    result: dict[int, str] = {}
    for wanted, lines in _batches(rows, targets, speakers, _prompt_budget(llm, TRANSLATE_SYSTEM)):
        answer = llm.complete(TRANSLATE_SYSTEM, "Transcription (les passages à traduire sont étoilés) :\n\n" + "\n".join(lines))
        batch: dict[int, str] = {}
        for line in answer.splitlines():
            m = re.match(r"^\s*\*?\s*(\d+)\s*(?:\t|[:\-–—|]\s?|\s{2,})\s*(.+?)\s*$", line)
            if m and int(m.group(1)) in wanted:
                batch[int(rows[int(m.group(1))]["id"])] = m.group(2)
        result.update(batch)
        if on_batch is not None and batch:
            on_batch(batch)
    return result


NOTES_SYSTEM = """Tu prépares le compte rendu d'une longue réunion, dont tu reçois une partie de la transcription \
automatique. Rédige en français des notes détaillées et fidèles de cette partie : sujets abordés, positions de \
chacun, chiffres, décisions, actions avec leur responsable et leur échéance, questions restées ouvertes. Garde les \
horodatages utiles. N'invente rien ; signale ce qui est incertain. Réponds uniquement avec les notes."""


def split_text(text: str, budget: int) -> list[str]:
    """Découpe un texte en parties d'au plus `budget` caractères, sans couper une ligne (sauf ligne géante)."""
    parts, current, size = [], [], 0
    for line in text.splitlines():
        while len(line) > budget:
            if current:  # les lignes en attente passent avant les morceaux de la ligne géante
                parts.append("\n".join(current))
                current, size = [], 0
            parts.append(line[:budget])
            line = line[budget:]
        if current and size + len(line) + 1 > budget:
            parts.append("\n".join(current))
            current, size = [], 0
        current.append(line)
        size += len(line) + 1
    if current:
        parts.append("\n".join(current))
    return parts


def summarize_meeting(llm: LLM, title: str, transcript: str, markers: Sequence[dict], screen_notes: str = "",
                      participants: Sequence[str] = ()) -> str:
    full_budget = _prompt_budget(llm, SUMMARY_SYSTEM)
    lines = [f"- [{fmt_ts(m['t'])}] {m['text'] or '(marqueur sans note)'}" for m in markers]
    # Le bloc des marqueurs ne peut pas dépasser le tiers de la place disponible : on garde les premiers
    cap = full_budget // 3
    if lines and sum(len(x) + 1 for x in lines) > cap:
        reserve = len(f"(… {len(lines)} marqueurs suivants omis, faute de place)") + 1
        kept, size = [], reserve
        for x in lines:
            if size + len(x) + 1 > cap:
                break
            kept.append(x)
            size += len(x) + 1
        lines = kept + [f"(… {len(markers) - len(kept)} marqueurs suivants omis, faute de place)"]
    notes = "\n".join(lines) or "(aucun)"
    header = f"Réunion : {title}\n\n"
    if participants:
        header += ("Personnes invitées d'après le calendrier (présence non confirmée : ne les cite comme participants "
                   "que si la transcription le montre ; sers-t'en pour l'orthographe des noms) : "
                   + ", ".join(participants) + "\n\n")
    header += f"Notes et marqueurs posés pendant la réunion :\n{notes}\n\n"
    if screen_notes.strip():
        shown = screen_notes.strip()
        if len(shown) > full_budget // 4:
            shown = shown[: full_budget // 4] + "\n(… suite des captures omise, faute de place)"
        header += (
            "Contenu affiché à l'écran pendant la réunion (diapositives, tableaux partagés ; lu sur des captures "
            "d'écran horodatées). Sers-t'en pour comprendre les sujets, retrouver les noms et chiffres et corriger "
            "les termes mal transcrits, sans le recopier :\n" + shown + "\n\n"
        )
    budget = full_budget - len(header)
    source = "Transcription"
    transcript = condense_transcript(transcript)
    # Transcription trop longue pour une seule demande : on la compacte en notes par partie, puis on recommence
    # sur les notes tant qu'elles ne tiennent pas. Chaque passe demande des notes plus courtes que la précédente,
    # si bien que le texte finit toujours par tenir, quelle que soit la durée de la réunion.
    for ratio in (0.4, 0.25, 0.15, 0.1, 0.06):
        if len(transcript) <= budget:
            break
        before = len(transcript)
        parts = split_text(transcript, _prompt_budget(llm, NOTES_SYSTEM) - 300)
        notes = []
        for i, part in enumerate(parts, 1):
            target = max(700, int(len(part) * ratio))
            asked = (f"Partie {i} sur {len(parts)}. Tes notes ne doivent pas dépasser {target} caractères : "
                     f"va à l'essentiel.\n\n{part}")
            notes.append(f"### Partie {i}/{len(parts)}\n" + llm.complete(NOTES_SYSTEM, asked).strip())
        transcript = "\n\n".join(notes)
        source = "Notes détaillées de la réunion (établies partie par partie)"
        if len(transcript) >= before:  # le moteur ne raccourcit pas : inutile d'insister
            break
    if len(transcript) > budget:
        raise LLMError(
            "Transcription trop longue pour le compte rendu, même après compactage "
            f"({len(transcript)} caractères pour {max(budget, 0)} permis)."
        )
    return llm.complete(SUMMARY_SYSTEM, f"{header}{source} :\n\n{transcript}").strip()


def condense_transcript(text: str) -> str:
    """Retire ce qui ne porte aucun sens (« [inaudible] », lignes réduites à une interjection) avant l'envoi au LLM."""
    out = []
    for line in text.splitlines():
        m = re.match(r"^(\[[\d:]+\] [^:]+ : )(.*)$", line)
        if not m:
            out.append(line)
            continue
        body = re.sub(r"\s*\[inaudible\]\s*", " ", m.group(2)).strip()
        if len(re.sub(r"\W", "", body)) >= 4:
            out.append(m.group(1) + body)
    return "\n".join(out)
