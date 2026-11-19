"""Base SQLite : réunions, marqueurs, locuteurs, segments de transcription.

Une connexion est ouverte par opération : simple et sûr entre le fil de
l'interface et le fil de traitement.
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS meetings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    started_at TEXT NOT NULL,
    duration REAL NOT NULL DEFAULT 0,
    folder TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'recording',  -- recording | recorded | processing | done | error
    error TEXT NOT NULL DEFAULT '',
    engine TEXT NOT NULL DEFAULT '',
    summary_md TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS markers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    meeting_id INTEGER NOT NULL REFERENCES meetings(id) ON DELETE CASCADE,
    t REAL NOT NULL,
    text TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS speakers (
    meeting_id INTEGER NOT NULL REFERENCES meetings(id) ON DELETE CASCADE,
    key TEXT NOT NULL,
    name TEXT NOT NULL,
    PRIMARY KEY (meeting_id, key)
);
CREATE TABLE IF NOT EXISTS segments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    meeting_id INTEGER NOT NULL REFERENCES meetings(id) ON DELETE CASCADE,
    start REAL NOT NULL,
    end REAL NOT NULL,
    speaker TEXT NOT NULL,
    text TEXT NOT NULL,
    text_fr TEXT NOT NULL DEFAULT '',
    lang TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_segments_meeting ON segments(meeting_id, start);
"""


class Store:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as c:
            c.executescript(SCHEMA)
            columns = {row["name"] for row in c.execute("PRAGMA table_info(segments)")}
            if "text_raw" not in columns:  # texte reconnu avant correction (vide : jamais corrigé)
                c.execute("ALTER TABLE segments ADD COLUMN text_raw TEXT NOT NULL DEFAULT ''")

    @contextmanager
    def _conn(self):
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    # --- réunions ---
    def create_meeting(self, title: str, started_at: str, folder: str) -> int:
        with self._conn() as c:
            cur = c.execute(
                "INSERT INTO meetings (title, started_at, folder) VALUES (?, ?, ?)", (title, started_at, folder)
            )
            return int(cur.lastrowid)

    def update_meeting(self, meeting_id: int, **values) -> None:
        if not values:
            return
        cols = ", ".join(f"{k} = ?" for k in values)
        with self._conn() as c:
            c.execute(f"UPDATE meetings SET {cols} WHERE id = ?", (*values.values(), meeting_id))

    def get_meeting(self, meeting_id: int) -> sqlite3.Row | None:
        with self._conn() as c:
            return c.execute("SELECT * FROM meetings WHERE id = ?", (meeting_id,)).fetchone()

    def list_meetings(self, search: str = "") -> list[sqlite3.Row]:
        with self._conn() as c:
            if not search.strip():
                return c.execute("SELECT * FROM meetings ORDER BY started_at DESC").fetchall()
            like = f"%{search.strip()}%"
            return c.execute(
                """SELECT * FROM meetings m WHERE m.title LIKE ?1 OR m.summary_md LIKE ?1
                   OR EXISTS (SELECT 1 FROM segments s WHERE s.meeting_id = m.id
                              AND (s.text LIKE ?1 OR s.text_fr LIKE ?1))
                   ORDER BY m.started_at DESC""",
                (like,),
            ).fetchall()

    def meetings_with_status(self, status: str) -> list[sqlite3.Row]:
        with self._conn() as c:
            return c.execute("SELECT * FROM meetings WHERE status = ?", (status,)).fetchall()

    def delete_meeting(self, meeting_id: int) -> None:
        with self._conn() as c:
            c.execute("DELETE FROM meetings WHERE id = ?", (meeting_id,))

    # --- marqueurs ---
    def add_marker(self, meeting_id: int, t: float, text: str = "") -> int:
        with self._conn() as c:
            cur = c.execute("INSERT INTO markers (meeting_id, t, text) VALUES (?, ?, ?)", (meeting_id, t, text))
            return int(cur.lastrowid)

    def set_marker_text(self, marker_id: int, text: str) -> None:
        with self._conn() as c:
            c.execute("UPDATE markers SET text = ? WHERE id = ?", (text, marker_id))

    def list_markers(self, meeting_id: int) -> list[sqlite3.Row]:
        with self._conn() as c:
            return c.execute("SELECT * FROM markers WHERE meeting_id = ? ORDER BY t", (meeting_id,)).fetchall()

    # --- transcription ---
    def replace_transcript(self, meeting_id: int, segments: list[dict], speakers: dict[str, str]) -> None:
        """Remplace segments et locuteurs. `speakers` : {clé : nom définitif} (voir merge.resolve_names)."""
        with self._conn() as c:
            c.execute("DELETE FROM segments WHERE meeting_id = ?", (meeting_id,))
            c.execute("DELETE FROM speakers WHERE meeting_id = ?", (meeting_id,))
            c.executemany(
                "INSERT INTO speakers (meeting_id, key, name) VALUES (?, ?, ?)",
                [(meeting_id, k, v) for k, v in speakers.items()],
            )
            c.executemany(
                "INSERT INTO segments (meeting_id, start, end, speaker, text, text_fr, lang) VALUES (?,?,?,?,?,?,?)",
                [
                    (meeting_id, s["start"], s["end"], s["speaker"], s["text"], s.get("text_fr", ""), s.get("lang", ""))
                    for s in segments
                ],
            )

    def set_translations(self, translations: dict[int, str]) -> None:
        with self._conn() as c:
            c.executemany("UPDATE segments SET text_fr = ? WHERE id = ?", [(fr, sid) for sid, fr in translations.items()])

    def set_corrections(self, corrections: dict[int, str]) -> None:
        """Remplace le texte de segments par sa version corrigée, en gardant le texte reconnu d'origine."""
        with self._conn() as c:
            c.executemany(
                "UPDATE segments SET text_raw = CASE WHEN text_raw = '' THEN text ELSE text_raw END, text = ? WHERE id = ?",
                [(text, sid) for sid, text in corrections.items()],
            )

    def list_segments(self, meeting_id: int) -> list[sqlite3.Row]:
        with self._conn() as c:
            return c.execute("SELECT * FROM segments WHERE meeting_id = ? ORDER BY start", (meeting_id,)).fetchall()

    def speakers(self, meeting_id: int) -> dict[str, str]:
        with self._conn() as c:
            return dict(c.execute("SELECT key, name FROM speakers WHERE meeting_id = ?", (meeting_id,)).fetchall())

    def rename_speaker(self, meeting_id: int, key: str, name: str) -> None:
        with self._conn() as c:
            c.execute("UPDATE speakers SET name = ? WHERE meeting_id = ? AND key = ?", (name, meeting_id, key))
