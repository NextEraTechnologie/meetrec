"""Serveur MeetRec : API JSON + application web installable (PWA), pour le navigateur, le téléphone et le widget Windows.

Une seule personne l'utilise : l'accès se fait par un jeton (variable MEETREC_TOKEN, ou fichier server_token créé
au premier démarrage). Le traitement des réunions (transcription sur GPU, voix, compte rendu) passe par une file
d'attente : voir runner.py. Mettre un proxy HTTPS devant (Caddy dans docker-compose.yml).
"""
from __future__ import annotations

import hmac
import os
import re
import secrets
import tempfile
from dataclasses import fields
from datetime import datetime
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .. import APP_NAME, __version__
from ..audio import AUDIO_FILE
from ..config import (
    CONFIG_DIR, SECRET_ANTHROPIC, SECRET_CALENDAR, SECRET_CLOUD_STT, SECRET_GMAIL, SECRET_OPENAI, SECRET_WORKER,
    SECRET_WORKER_HOOK, VOICES_DB, Settings, get_secret, set_secret,
)
from ..export import build_markdown, write_docx
from ..export.document import speaking_time_lines, transcript_rows
from ..pipeline.merge import is_default_name, paragraphs, speaking_time
from ..store.db import Store
from ..store.voices import VoiceStore
from .runner import JobRunner

WEB_DIR = Path(__file__).parent / "web"

# Réglages modifiables depuis l'interface web
PUBLIC_SETTINGS = [
    "llm_engine", "openai_base_url", "openai_model", "llm_fast_model", "llm_max_prompt_chars", "claude_model",
    "ollama_url", "ollama_model", "hermes_path", "hermes_reasoning",
    "stt_engine", "whisper_model", "whisper_device", "languages", "darija_model", "cloud_base_url", "cloud_model",
    "diarize", "translate_english", "correct_transcript", "export_md", "export_docx", "email_enabled", "email_address",
    "worker_url", "worker_wake_url", "worker_stop_url", "worker_idle_minutes",
]
# Secrets : écrits depuis l'interface, jamais relus (on indique seulement s'ils existent)
SECRETS = {
    "llm_api_key": SECRET_OPENAI, "anthropic_api_key": SECRET_ANTHROPIC, "cloud_stt_api_key": SECRET_CLOUD_STT,
    "gmail_app_password": SECRET_GMAIL, "calendar_source": SECRET_CALENDAR, "worker_token": SECRET_WORKER,
    "worker_hook": SECRET_WORKER_HOOK,
}


def load_token() -> str:
    token = os.environ.get("MEETREC_TOKEN", "").strip()
    if token:
        return token
    path = CONFIG_DIR / "server_token"
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        token = secrets.token_urlsafe(32)
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        path.write_text(token, encoding="utf-8")
        print(f"Jeton d'accès créé dans {path} : {token}")
        return token


class NewMeeting(BaseModel):
    title: str = ""
    started_at: str = ""


class ProcessRequest(BaseModel):
    summary_only: bool = False
    options: dict = {}


class Rename(BaseModel):
    name: str


class Title(BaseModel):
    title: str


class Marker(BaseModel):
    t: float
    text: str = ""


def create_app(data_dir: Path | str | None = None, token: str | None = None, start_runner: bool = True) -> FastAPI:
    settings = Settings.load()
    if data_dir:
        settings.data_dir = str(data_dir)
    data = Path(settings.data_dir)
    data.mkdir(parents=True, exist_ok=True)
    store = Store(data / "meetrec.db")
    voices = VoiceStore(VOICES_DB)
    state = {"settings": settings}
    runner = JobRunner(lambda: state["settings"], store, voices)
    access_token = token if token is not None else load_token()

    app = FastAPI(title=APP_NAME, version=__version__, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.store, app.state.runner, app.state.voices = store, runner, voices

    def auth(request: Request) -> None:
        given = request.headers.get("authorization", "")
        given = given[7:] if given.lower().startswith("bearer ") else request.query_params.get("token", "")
        if not given or not hmac.compare_digest(given.encode(), access_token.encode()):
            raise HTTPException(401, "Jeton invalide")

    def meeting_or_404(meeting_id: int):
        meeting = store.get_meeting(meeting_id)
        if meeting is None:
            raise HTTPException(404, "Réunion introuvable")
        return meeting

    def folder_of(meeting) -> Path:
        return Path(meeting["folder"])

    def summary(meeting) -> dict:
        info = runner.progress.get(meeting["id"], {}) if runner.is_active(meeting["id"]) else {}
        return {
            "id": meeting["id"], "title": meeting["title"], "started_at": meeting["started_at"],
            "duration": meeting["duration"], "status": meeting["status"], "error": meeting["error"],
            "percent": info.get("percent"), "message": info.get("message", ""),
        }

    # --- accueil et état ---
    @app.get("/api/health")
    def health():
        return {"ok": True, "version": __version__, "worker": bool(state["settings"].worker_url)}

    api = [Depends(auth)]

    # --- réunions ---
    @app.get("/api/meetings", dependencies=api)
    def list_meetings(q: str = ""):
        return [summary(m) for m in store.list_meetings(q)]

    @app.post("/api/meetings", dependencies=api)
    def create_meeting(body: NewMeeting):
        started = body.started_at or datetime.now().isoformat(timespec="seconds")
        try:
            when = datetime.fromisoformat(started)
        except ValueError:
            raise HTTPException(400, "Date invalide")
        title = body.title.strip() or f"Réunion du {when:%d/%m/%Y à %H:%M}"
        folder = Path(state["settings"].data_dir) / f"{when:%Y-%m-%d_%H%M%S}"
        n = 1
        while folder.exists():  # deux réunions dans la même seconde
            n += 1
            folder = folder.with_name(f"{when:%Y-%m-%d_%H%M%S}-{n}")
        folder.mkdir(parents=True)
        return {"id": store.create_meeting(title, when.isoformat(timespec="seconds"), str(folder))}

    @app.get("/api/meetings/{meeting_id}", dependencies=api)
    def get_meeting(meeting_id: int):
        m = meeting_or_404(meeting_id)
        rows = transcript_rows(store, meeting_id)
        speakers = store.speakers(meeting_id)
        known = {p.name.casefold() for p in voices.profiles()}
        embeddings = voices.meeting(m["folder"])
        return {
            **summary(m), "summary_md": m["summary_md"], "engine": m["engine"],
            "has_audio": (folder_of(m) / AUDIO_FILE).exists(),
            "speakers": [
                {"key": k, "name": n,
                 "voice": "memorized" if n.casefold() in known else ("unknown" if k in embeddings else "none")}
                for k, n in speakers.items()
            ],
            "transcript": [{"start": p["start"], "speaker": p["speaker"], "text": p["text"]} for p in paragraphs(rows)],
            "speaking_time": speaking_time(rows),
            "markers": [{"t": k["t"], "text": k["text"]} for k in store.list_markers(meeting_id)],
        }

    @app.patch("/api/meetings/{meeting_id}", dependencies=api)
    def rename_meeting(meeting_id: int, body: Title):
        meeting_or_404(meeting_id)
        if body.title.strip():
            store.update_meeting(meeting_id, title=body.title.strip())
        return {"ok": True}

    @app.delete("/api/meetings/{meeting_id}", dependencies=api)
    def delete_meeting(meeting_id: int):
        import shutil

        m = meeting_or_404(meeting_id)
        if m["status"] in ("processing",) or runner.is_active(meeting_id):
            raise HTTPException(409, "Traitement en cours")
        folder = folder_of(m)
        voices.delete_meeting(m["folder"])
        store.delete_meeting(meeting_id)
        if folder.exists() and folder.resolve().parent == Path(state["settings"].data_dir).resolve():
            shutil.rmtree(folder, ignore_errors=True)
        return {"ok": True}

    # --- envoi de l'audio ---
    @app.put("/api/meetings/{meeting_id}/audio", dependencies=api)
    async def put_audio(meeting_id: int, request: Request, duration: float = 0.0):
        """Reçoit audio.opus (stéréo : gauche = micro, droite = son du PC), tel que le produit le widget Windows."""
        m = meeting_or_404(meeting_id)
        target = folder_of(m) / AUDIO_FILE
        tmp = target.with_suffix(".upload")
        size = 0
        with open(tmp, "wb") as f:
            async for chunk in request.stream():
                f.write(chunk)
                size += len(chunk)
        if size == 0:
            tmp.unlink(missing_ok=True)
            raise HTTPException(400, "Fichier vide")
        tmp.replace(target)
        store.update_meeting(meeting_id, **({"duration": duration} if duration > 0 else {}))
        return {"ok": True, "bytes": size}

    @app.post("/api/meetings/{meeting_id}/upload", dependencies=api)
    async def upload_audio(meeting_id: int, file: UploadFile, track: str = "mic"):
        """Reçoit un enregistrement quelconque (navigateur, téléphone) comme piste du micro ou du son du PC."""
        from ..audio.importer import import_audio

        m = meeting_or_404(meeting_id)
        suffix = Path(file.filename or "").suffix or ".webm"
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
            while chunk := await file.read(1 << 20):
                tmp.write(chunk)
        try:
            seconds = import_audio(Path(tmp.name), folder_of(m), track)
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        finally:
            Path(tmp.name).unlink(missing_ok=True)
        (folder_of(m) / AUDIO_FILE).unlink(missing_ok=True)  # sera recompressé au traitement
        store.update_meeting(meeting_id, duration=max(m["duration"], seconds))
        return {"ok": True, "seconds": seconds}

    @app.put("/api/meetings/{meeting_id}/screens/{name}", dependencies=api)
    async def put_screen(meeting_id: int, name: str, request: Request):
        m = meeting_or_404(meeting_id)
        if not re.fullmatch(r"\d{1,8}\.jpg", name):
            raise HTTPException(400, "Nom de capture invalide")
        folder = folder_of(m) / "screens"
        folder.mkdir(exist_ok=True)
        (folder / name).write_bytes(await request.body())
        return {"ok": True}

    @app.post("/api/meetings/{meeting_id}/markers", dependencies=api)
    def add_marker(meeting_id: int, body: Marker):
        meeting_or_404(meeting_id)
        return {"id": store.add_marker(meeting_id, body.t, body.text)}

    @app.post("/api/meetings/{meeting_id}/process", dependencies=api)
    def process(meeting_id: int, body: ProcessRequest | None = None):
        m = meeting_or_404(meeting_id)
        body = body or ProcessRequest()
        folder = folder_of(m)
        if not body.summary_only and not any((folder / n).exists() for n in (AUDIO_FILE, "mic.pcm", "system.pcm")):
            raise HTTPException(409, "Aucun audio reçu pour cette réunion")
        if not runner.enqueue(meeting_id, body.summary_only, body.options):
            raise HTTPException(409, "Déjà en file d'attente")
        return {"ok": True}

    # --- résultats ---
    @app.get("/api/meetings/{meeting_id}/audio", dependencies=api)
    def get_audio(meeting_id: int):
        path = folder_of(meeting_or_404(meeting_id)) / AUDIO_FILE
        if not path.exists():
            raise HTTPException(404, "Pas d'audio")
        return FileResponse(path, media_type="audio/ogg")

    @app.get("/api/meetings/{meeting_id}/export", dependencies=api)
    def export_json(meeting_id: int):
        """Tout le résultat d'une réunion, pour que le widget Windows le recopie dans son historique local."""
        m = meeting_or_404(meeting_id)
        return {
            "title": m["title"], "started_at": m["started_at"], "duration": m["duration"], "engine": m["engine"],
            "status": m["status"], "error": m["error"], "summary_md": m["summary_md"],
            "speakers": store.speakers(meeting_id),
            "segments": [dict(start=s["start"], end=s["end"], speaker=s["speaker"], text=s["text"],
                              text_fr=s["text_fr"], lang=s["lang"]) for s in store.list_segments(meeting_id)],
        }

    @app.get("/api/meetings/{meeting_id}/report.md", dependencies=api)
    def report_md(meeting_id: int):
        meeting_or_404(meeting_id)
        return Response(build_markdown(store, meeting_id), media_type="text/markdown; charset=utf-8")

    @app.get("/api/meetings/{meeting_id}/report.docx", dependencies=api)
    def report_docx(meeting_id: int):
        meeting_or_404(meeting_id)
        tmp = Path(tempfile.mkstemp(suffix=".docx")[1])
        write_docx(build_markdown(store, meeting_id), tmp)
        return FileResponse(tmp, filename="compte-rendu.docx",
                            media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document")

    @app.put("/api/meetings/{meeting_id}/speakers/{key}", dependencies=api)
    def rename_speaker(meeting_id: int, key: str, body: Rename):
        m = meeting_or_404(meeting_id)
        name = body.name.strip()
        if not name:
            raise HTTPException(400, "Nom vide")
        store.rename_speaker(meeting_id, key, name)
        memorized = False
        voice = voices.meeting(m["folder"]).get(key)
        if state["settings"].voice_recognition and voice is not None and not is_default_name(name):
            embedding, model, _recognized = voice
            voices.enroll(name, embedding, model, source=(m["folder"], key))
            memorized = True
        return {"ok": True, "memorized": memorized}

    # --- voix mémorisées ---
    @app.get("/api/voices", dependencies=api)
    def list_voices():
        return [{"id": p.id, "name": p.name, "samples": p.samples, "updated_at": p.updated_at} for p in voices.profiles()]

    @app.delete("/api/voices/{voice_id}", dependencies=api)
    def delete_voice(voice_id: int):
        voices.delete_profile(voice_id)
        return {"ok": True}

    # --- réglages ---
    @app.get("/api/settings", dependencies=api)
    def get_settings():
        s = state["settings"]
        return {
            "settings": {name: getattr(s, name) for name in PUBLIC_SETTINGS},
            "secrets": {name: bool(get_secret(secret)) for name, secret in SECRETS.items()},
        }

    @app.put("/api/settings", dependencies=api)
    async def put_settings(request: Request):
        body = await request.json()
        s: Settings = state["settings"]
        types = {f.name: f.type for f in fields(Settings)}
        for name, value in (body.get("settings") or {}).items():
            if name not in PUBLIC_SETTINGS:
                continue
            kind = types[name]
            if kind in ("bool", bool):
                value = bool(value)
            elif kind in ("int", int):
                value = int(value)
            else:
                value = str(value).strip()
            setattr(s, name, value)
        s.save()
        for name, value in (body.get("secrets") or {}).items():
            if name in SECRETS and isinstance(value, str) and value != "":
                set_secret(SECRETS[name], value.strip())
        for name in body.get("clear_secrets") or []:
            if name in SECRETS:
                set_secret(SECRETS[name], "")
        return {"ok": True}

    # --- application web ---
    if WEB_DIR.is_dir():
        app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")

    @app.exception_handler(Exception)
    async def unexpected(_request: Request, exc: Exception):
        return JSONResponse({"detail": f"Erreur interne : {exc}"}, status_code=500)

    if start_runner:
        runner.start()
        _resume_interrupted(store, runner, state)
    return app


def _resume_interrupted(store: Store, runner: JobRunner, state: dict) -> None:
    """Relance les traitements interrompus par un redémarrage du serveur."""
    for m in store.meetings_with_status("processing"):
        runner.enqueue(m["id"])
