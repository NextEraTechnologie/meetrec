"""Empreintes vocales : voix mémorisées (profils) et empreintes des locuteurs de chaque réunion.

Ce sont des données biométriques. Elles sont rangées à part, dans %APPDATA%\\MeetRec\\voices.db,
et non dans le dossier des réunions, qui peut être synchronisé dans le cloud (OneDrive).
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import numpy as np

SCHEMA = """
CREATE TABLE IF NOT EXISTS profiles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    model TEXT NOT NULL,
    embedding BLOB NOT NULL,
    samples INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL,
    UNIQUE (name, model)
);
CREATE TABLE IF NOT EXISTS meeting_voices (
    folder TEXT NOT NULL,
    key TEXT NOT NULL,
    model TEXT NOT NULL,
    embedding BLOB NOT NULL,
    recognized TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (folder, key)
);
CREATE TABLE IF NOT EXISTS contributions (
    folder TEXT NOT NULL,
    key TEXT NOT NULL,
    model TEXT NOT NULL,
    name TEXT NOT NULL,
    embedding BLOB NOT NULL,
    PRIMARY KEY (folder, key, model)
);
"""


@dataclass
class Profile:
    id: int
    name: str
    embedding: np.ndarray
    samples: int
    updated_at: str


def _blob(vector: np.ndarray) -> bytes:
    return np.asarray(vector, dtype="<f4").tobytes()


def _vector(blob: bytes) -> np.ndarray:
    return np.frombuffer(blob, dtype="<f4").copy()


def _unit(vector: np.ndarray) -> np.ndarray:
    norm = float(np.linalg.norm(vector))
    return vector / norm if norm > 0 else vector


class VoiceStore:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as c:
            c.executescript(SCHEMA)

    @contextmanager
    def _conn(self):
        conn = sqlite3.connect(self.path, timeout=10)
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    # --- voix mémorisées ---
    def profiles(self, model: str | None = None) -> list[Profile]:
        with self._conn() as c:
            sql = "SELECT id, name, embedding, samples, updated_at FROM profiles"
            rows = c.execute(sql + (" WHERE model = ?" if model else "") + " ORDER BY name COLLATE NOCASE",
                             (model,) if model else ()).fetchall()
        return [Profile(r[0], r[1], _vector(r[2]), r[3], r[4]) for r in rows]

    def enroll(self, name: str, embedding: np.ndarray, model: str, source: tuple[str, str] | None = None) -> None:
        """Crée la voix `name`, ou affine son empreinte si elle existe déjà (moyenne des échantillons).

        Avec `source=(dossier, clé du locuteur)`, l'apport de ce locuteur est mémorisé : s'il est renommé
        plus tard, il quitte l'ancienne voix et rejoint la nouvelle, dont l'empreinte est recalculée
        comme la moyenne de ses apports. Une voix sans apport enregistré (anciennes données, ou
        `source=None`) garde la moyenne incrémentale.
        """
        name = name.strip()
        now = datetime.now().isoformat(timespec="seconds")
        with self._conn() as c:
            if source is not None:
                folder, key = source
                previous = c.execute(
                    "SELECT name FROM contributions WHERE folder = ? AND key = ? AND model = ?", (folder, key, model)
                ).fetchone()
                affected = [name]
                if previous is not None and previous[0].casefold() != name.casefold():
                    affected.append(previous[0])
                self._adopt_legacy(c, name, model)
                c.execute("INSERT OR REPLACE INTO contributions (folder, key, model, name, embedding) VALUES (?,?,?,?,?)",
                          (folder, key, model, name, _blob(_unit(np.asarray(embedding, dtype=np.float32)))))
                for affected_name in affected:
                    self._recompute(c, affected_name, model, now)
                return
            row = c.execute(
                "SELECT id, embedding, samples FROM profiles WHERE name = ? COLLATE NOCASE AND model = ?", (name, model)
            ).fetchone()
            if row is None:
                c.execute("INSERT INTO profiles (name, model, embedding, samples, updated_at) VALUES (?,?,?,1,?)",
                          (name, model, _blob(_unit(embedding)), now))
            else:
                merged = _unit(_vector(row[1]) * row[2] + _unit(np.asarray(embedding, dtype=np.float32)))
                c.execute("UPDATE profiles SET embedding = ?, samples = ?, updated_at = ? WHERE id = ?",
                          (_blob(merged), row[2] + 1, now, row[0]))

    @staticmethod
    def _adopt_legacy(c: sqlite3.Connection, name: str, model: str) -> None:
        """Une voix créée sans apports enregistrés les reçoit (un par échantillon), pour que le recalcul la conserve."""
        row = c.execute("SELECT embedding, samples FROM profiles WHERE name = ? COLLATE NOCASE AND model = ?",
                        (name, model)).fetchone()
        if row is None:
            return
        has = c.execute("SELECT 1 FROM contributions WHERE name = ? COLLATE NOCASE AND model = ?", (name, model)).fetchone()
        if has is None:
            c.executemany(
                "INSERT OR REPLACE INTO contributions (folder, key, model, name, embedding) VALUES (?,?,?,?,?)",
                [("", f"ancien:{name.casefold()}:{i}", model, name, row[0]) for i in range(max(1, row[1]))],
            )

    @staticmethod
    def _recompute(c: sqlite3.Connection, name: str, model: str, now: str) -> None:
        """Empreinte d'une voix = moyenne normalisée de ses apports ; sans apport, la voix disparaît."""
        rows = c.execute("SELECT embedding FROM contributions WHERE name = ? COLLATE NOCASE AND model = ?",
                         (name, model)).fetchall()
        if not rows:
            c.execute("DELETE FROM profiles WHERE name = ? COLLATE NOCASE AND model = ?", (name, model))
            return
        mean = _unit(np.mean([_unit(_vector(r[0])) for r in rows], axis=0))
        updated = c.execute("UPDATE profiles SET embedding = ?, samples = ?, updated_at = ? WHERE name = ? COLLATE NOCASE AND model = ?",
                            (_blob(mean), len(rows), now, name, model)).rowcount
        if not updated:
            c.execute("INSERT INTO profiles (name, model, embedding, samples, updated_at) VALUES (?,?,?,?,?)",
                      (name, model, _blob(mean), len(rows), now))

    def delete_profile(self, profile_id: int) -> None:
        with self._conn() as c:
            row = c.execute("SELECT name, model FROM profiles WHERE id = ?", (profile_id,)).fetchone()
            if row is not None:
                c.execute("DELETE FROM contributions WHERE name = ? COLLATE NOCASE AND model = ?", row)
            c.execute("DELETE FROM profiles WHERE id = ?", (profile_id,))

    def delete_all(self) -> None:
        """Efface toutes les empreintes : voix mémorisées et empreintes par réunion."""
        with self._conn() as c:
            c.execute("DELETE FROM contributions")
            c.execute("DELETE FROM profiles")
            c.execute("DELETE FROM meeting_voices")

    # --- empreintes des locuteurs d'une réunion ---
    def save_meeting(self, folder: str, model: str, voices: dict[str, np.ndarray], recognized: dict[str, str]) -> None:
        with self._conn() as c:
            c.execute("DELETE FROM meeting_voices WHERE folder = ?", (folder,))
            c.executemany(
                "INSERT INTO meeting_voices (folder, key, model, embedding, recognized) VALUES (?,?,?,?,?)",
                [(folder, key, model, _blob(emb), recognized.get(key, "")) for key, emb in voices.items()],
            )

    def meeting(self, folder: str) -> dict[str, tuple[np.ndarray, str, str]]:
        """{clé du locuteur : (empreinte, modèle, nom reconnu automatiquement ou '')}"""
        with self._conn() as c:
            rows = c.execute(
                "SELECT key, embedding, model, recognized FROM meeting_voices WHERE folder = ?", (folder,)
            ).fetchall()
        return {r[0]: (_vector(r[1]), r[2], r[3]) for r in rows}

    def delete_meeting(self, folder: str) -> None:
        with self._conn() as c:
            c.execute("DELETE FROM meeting_voices WHERE folder = ?", (folder,))
