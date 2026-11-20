"""Traitement d'une réunion par le serveur MeetRec (widget Windows en « mode serveur »).

Le PC compresse l'enregistrement, l'envoie au serveur (qui transcrit sur son GPU, sépare les voix, rédige le
compte rendu), suit l'avancement, puis recopie le résultat dans l'historique local, où exports et e-mail sont
produits comme d'habitude. L'enregistrement reste aussi sur ce PC.
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Callable

import httpx

from ..audio import AUDIO_FILE
from ..audio.encode import encode_folder
from ..config import SECRET_SERVER, Settings, get_secret
from ..store.db import Store
from .job import Report, email_report
from .screens import SCREENS_DIR

SERVER_FILE = "serveur.json"   # identifiant de la réunion côté serveur
CHUNK = 1 << 20


class ServerError(RuntimeError):
    pass


def _client(settings: Settings) -> httpx.Client:
    token = get_secret(SECRET_SERVER)
    if not token:
        raise ServerError("Jeton du serveur manquant (Réglages → Serveur).")
    return httpx.Client(base_url=settings.server_url.rstrip("/"), headers={"Authorization": f"Bearer {token}"},
                        timeout=httpx.Timeout(60.0, connect=15.0))


def _check(response: httpx.Response) -> httpx.Response:
    if response.status_code == 401:
        raise ServerError("Jeton du serveur refusé (Réglages → Serveur).")
    if response.status_code >= 400:
        try:
            detail = response.json().get("detail", response.text)
        except ValueError:
            detail = response.text
        raise ServerError(f"Erreur du serveur ({response.status_code}) : {str(detail)[:200]}")
    return response


def _remote_id(folder: Path) -> int | None:
    try:
        return int(json.loads((folder / SERVER_FILE).read_text(encoding="utf-8"))["id"])
    except (OSError, ValueError, KeyError):
        return None


def upload(client: httpx.Client, meeting, store: Store, folder: Path, report: Report) -> int:
    """Crée la réunion sur le serveur si besoin et lui envoie audio, captures d'écran et marqueurs."""
    remote = _remote_id(folder)
    if remote is None:
        created = _check(client.post("/api/meetings", json={"title": meeting["title"], "started_at": meeting["started_at"]}))
        remote = created.json()["id"]
        (folder / SERVER_FILE).write_text(json.dumps({"id": remote}), encoding="utf-8")
        for marker in store.list_markers(meeting["id"]):
            _check(client.post(f"/api/meetings/{remote}/markers", json={"t": marker["t"], "text": marker["text"]}))
    audio = folder / AUDIO_FILE
    if audio.exists():
        size = audio.stat().st_size
        sent = [0]

        def blocks():
            with open(audio, "rb") as f:
                while chunk := f.read(CHUNK):
                    sent[0] += len(chunk)
                    report(f"Transfert de l'audio : {int(100 * sent[0] / max(1, size))} %")
                    yield chunk

        report("Transfert de l'audio : 0 %")
        _check(client.put(f"/api/meetings/{remote}/audio", params={"duration": meeting["duration"]}, content=blocks(),
                          timeout=httpx.Timeout(1800.0, connect=15.0)))
    for image in sorted((folder / SCREENS_DIR).glob("*.jpg")):
        _check(client.put(f"/api/meetings/{remote}/screens/{image.name}", content=image.read_bytes()))
    return remote


def wait(client: httpx.Client, remote: int, report: Report, sleep: Callable[[float], None] = time.sleep) -> dict:
    last, failures = "", 0
    while True:
        try:
            data = _check(client.get(f"/api/meetings/{remote}")).json()
            failures = 0
        except (httpx.HTTPError, ValueError) as exc:
            failures += 1
            if failures > 120:  # ~3 min hors ligne
                raise ServerError(f"Le serveur ne répond plus : {exc}") from exc
            sleep(1.5)
            continue
        if data.get("percent") is None and data["status"] in ("done", "error"):
            return data
        message = data.get("message") or ""
        if message and message != last:
            last = message
            report(message)
        sleep(1.5)


def pull(client: httpx.Client, remote: int, meeting_id: int, store: Store) -> dict:
    """Recopie transcription, locuteurs et compte rendu du serveur dans l'historique local."""
    from .. import context

    data = _check(client.get(f"/api/meetings/{remote}/export")).json()
    store.replace_transcript(meeting_id, data["segments"], data["speakers"])
    values = {"summary_md": data["summary_md"], "engine": data["engine"] or "serveur MeetRec"}
    local = store.get_meeting(meeting_id)
    if data["title"] and context.DEFAULT_TITLE.match(local["title"]) and not context.DEFAULT_TITLE.match(data["title"]):
        values["title"] = data["title"]
    store.update_meeting(meeting_id, **values)
    return data


def process_remote(meeting_id: int, settings: Settings, store: Store, report: Report, summary_only: bool = False) -> str:
    """Équivalent de job.process_meeting, avec le serveur pour la partie lourde. Renvoie un avertissement éventuel."""
    from ..export import export_meeting

    meeting = store.get_meeting(meeting_id)
    folder = Path(meeting["folder"])
    store.update_meeting(meeting_id, status="processing", error="")
    report("Compression de l'audio…")
    encode_folder(folder)
    client = _client(settings)
    with client:
        remote = upload(client, meeting, store, folder, report)
        # Réglages valables pour ce traitement ; l'e-mail est envoyé d'ici (le serveur n'a pas forcément Gmail)
        options = {"diarize": settings.diarize, "languages": settings.languages,
                   "translate_english": settings.translate_english, "correct_transcript": settings.correct_transcript,
                   "screen_keep_images": settings.screen_keep_images, "email_enabled": False}
        _check(client.post(f"/api/meetings/{remote}/process", json={"summary_only": summary_only, "options": options}))
        final = wait(client, remote, report)
        if final["status"] == "error":
            raise ServerError(final["error"] or "Le serveur n'a pas pu traiter la réunion.")
        data = pull(client, remote, meeting_id, store)
    warning = data.get("error", "")
    report("Export…")
    files = export_meeting(store, meeting_id, folder, md=settings.export_md, docx=settings.export_docx)
    if settings.email_enabled:
        report("Envoi du compte rendu par e-mail…")
        warning = " ".join(w for w in (warning, email_report(meeting_id, settings, store, files)) if w)
    store.update_meeting(meeting_id, status="done", error=warning)
    return warning
