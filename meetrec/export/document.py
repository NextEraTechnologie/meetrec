"""Exports du compte rendu : Markdown et Word."""
from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

from ..pipeline.merge import paragraphs, speaking_time
from ..pipeline.summarize.base import fmt_ts
from ..store.db import Store


def transcript_rows(store: Store, meeting_id: int) -> list[dict]:
    """Segments prêts à afficher : nom du locuteur, texte français si le passage a été traduit."""
    speakers = store.speakers(meeting_id)
    return [
        dict(start=s["start"], end=s["end"], speaker=speakers.get(s["speaker"], s["speaker"]),
             text=s["text_fr"] or s["text"])
        for s in store.list_segments(meeting_id)
    ]


def transcript_text(store: Store, meeting_id: int) -> str:
    return "\n".join(f"[{fmt_ts(p['start'])}] {p['speaker']} : {p['text']}"
                     for p in paragraphs(transcript_rows(store, meeting_id)))


def speaking_time_lines(rows: list[dict]) -> list[str]:
    """Section « Temps de parole » en Markdown (vide s'il n'y a qu'un seul locuteur)."""
    stats = speaking_time(rows)
    if len(stats) < 2:
        return []
    out = ["## Temps de parole", ""]
    for s in stats:
        turns = f"{s['turns']} intervention" + ("s" if s["turns"] > 1 else "")
        out.append(f"- **{s['speaker']}** — {fmt_ts(s['seconds'])} ({s['share']:.0%}), {turns}")
    return out + [""]


def build_markdown(store: Store, meeting_id: int) -> str:
    m = store.get_meeting(meeting_id)
    started = datetime.fromisoformat(m["started_at"])
    rows = transcript_rows(store, meeting_id)
    names = list(dict.fromkeys(r["speaker"] for r in rows))
    out = [f"# {m['title']}", ""]
    meta = f"*{started:%d/%m/%Y à %H:%M} — durée {fmt_ts(m['duration'])}"
    if names:
        meta += " — " + ", ".join(names)
    out += [meta + "*", ""]
    if m["summary_md"].strip():
        out += [re.sub(r"\n{3,}", "\n\n", m["summary_md"].strip()), ""]
    out += speaking_time_lines(rows)
    markers = store.list_markers(meeting_id)
    if markers:
        out += ["## Notes et marqueurs", ""]
        out += [f"- **[{fmt_ts(k['t'])}]** {k['text'] or 'Marqueur'}" for k in markers]
        out.append("")
    out += ["## Transcription", ""]
    if rows:
        for p in paragraphs(rows):
            out += [f"**[{fmt_ts(p['start'])}] {p['speaker']} :** {p['text']}", ""]
    else:
        out += ["*(Aucune parole détectée.)*", ""]
    return "\n".join(out)


_INLINE = re.compile(r"(\*\*.+?\*\*|\*.+?\*)")


def _add_runs(paragraph, text: str) -> None:
    for part in _INLINE.split(text):
        if not part:
            continue
        if part.startswith("**") and part.endswith("**") and len(part) > 4:
            paragraph.add_run(part[2:-2]).bold = True
        elif part.startswith("*") and part.endswith("*") and len(part) > 2:
            paragraph.add_run(part[1:-1]).italic = True
        else:
            paragraph.add_run(part)


def write_docx(markdown: str, path: Path) -> None:
    """Convertit le Markdown simple produit par build_markdown (titres, puces, gras, italique)."""
    from docx import Document

    doc = Document()
    for line in markdown.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        heading = re.match(r"^(#{1,3})\s+(.*)$", stripped)
        bullet = re.match(r"^[-*]\s+(.*)$", stripped)
        numbered = re.match(r"^\d+[.)]\s+(.*)$", stripped)
        if heading:
            level = len(heading.group(1))
            doc.add_heading(heading.group(2), level=0 if level == 1 else level - 1)
        elif bullet:
            _add_runs(doc.add_paragraph(style="List Bullet"), bullet.group(1))
        elif numbered:
            _add_runs(doc.add_paragraph(style="List Number"), numbered.group(1))
        else:
            _add_runs(doc.add_paragraph(), stripped)
    doc.save(str(path))


def export_meeting(store: Store, meeting_id: int, folder: Path, md: bool = True, docx: bool = True,
                   basename: str = "compte-rendu") -> list[Path]:
    folder.mkdir(parents=True, exist_ok=True)
    markdown = build_markdown(store, meeting_id)
    written = []
    if md:
        path = folder / f"{basename}.md"
        path.write_text(markdown, encoding="utf-8")
        written.append(path)
    if docx:
        path = folder / f"{basename}.docx"
        write_docx(markdown, path)
        written.append(path)
    return written
