"""Worker GPU : reçoit l'audio d'une réunion, renvoie transcription et empreintes de voix.

Il ne garde aucune réunion : l'audio est effacé à la fin de chaque tâche. Un seul traitement à la fois (un GPU
n'en fait pas deux de front sans ralentir les deux). Protégé par un jeton (MEETREC_WORKER_TOKEN ou secret worker_token).
Lancement : python -m meetrec.server --worker   (ou l'image Docker du worker).
"""
from __future__ import annotations

import dataclasses
import hmac
import json
import os
import shutil
import tempfile
import threading
import traceback
import uuid
from pathlib import Path

from fastapi import Depends, FastAPI, Form, HTTPException, Request, UploadFile

from .. import __version__
from ..audio import AUDIO_FILE
from ..config import SECRET_WORKER, Settings, get_secret
from ..pipeline.analyze import LocalAnalyzer, analysis_to_json
from ..pipeline.job import percent_of
from ..pipeline.remote import SENT_SETTINGS


def create_worker(token: str | None = None, analyzer_factory=LocalAnalyzer) -> FastAPI:
    access = token if token is not None else (os.environ.get("MEETREC_WORKER_TOKEN") or get_secret(SECRET_WORKER))
    if not access:
        raise SystemExit("Jeton du worker manquant : définissez MEETREC_WORKER_TOKEN.")
    jobs: dict[str, dict] = {}
    gpu_lock = threading.Lock()
    app = FastAPI(title="MeetRec worker", docs_url=None, redoc_url=None, openapi_url=None)

    def auth(request: Request) -> None:
        given = request.headers.get("authorization", "")
        given = given[7:] if given.lower().startswith("bearer ") else ""
        if not given or not hmac.compare_digest(given.encode(), access.encode()):
            raise HTTPException(401, "Jeton invalide")

    @app.get("/health")
    def health():
        return {"ok": True, "version": __version__, "busy": gpu_lock.locked()}

    def run(job_id: str, folder: Path, settings: Settings) -> None:
        job = jobs[job_id]

        def report(message: str) -> None:
            job["message"] = message
            job["percent"] = percent_of(message, job["percent"])

        with gpu_lock:
            job["state"] = "running"
            try:
                job["result"] = analysis_to_json(analyzer_factory(settings).analyze(folder, report))
                job["state"] = "done"
            except Exception as exc:  # noqa: BLE001
                traceback.print_exc()
                job.update(state="error", error=str(exc))
            finally:
                shutil.rmtree(folder, ignore_errors=True)  # l'audio ne reste pas sur le worker

    @app.post("/jobs", dependencies=[Depends(auth)])
    async def submit(audio: UploadFile, settings: str = Form("{}")):
        try:
            sent = json.loads(settings)
        except ValueError:
            raise HTTPException(400, "Réglages illisibles")
        base = Settings.load()
        changes = {k: v for k, v in sent.items() if k in SENT_SETTINGS and v not in (None, "")}
        # un chemin de modèle propre au serveur n'existe pas ici : on garde celui du worker
        if changes.get("darija_model") and not Path(str(changes["darija_model"])).exists():
            changes.pop("darija_model")
        job_settings = dataclasses.replace(base, **changes)
        folder = Path(tempfile.mkdtemp(prefix="meetrec-worker-"))
        with open(folder / AUDIO_FILE, "wb") as f:
            while chunk := await audio.read(1 << 20):
                f.write(chunk)
        job_id = uuid.uuid4().hex
        jobs[job_id] = {"state": "queued", "message": "En attente du GPU", "percent": 0}
        threading.Thread(target=run, args=(job_id, folder, job_settings), daemon=True).start()
        return {"id": job_id}

    @app.get("/jobs/{job_id}", dependencies=[Depends(auth)])
    def status(job_id: str):
        job = jobs.get(job_id)
        if job is None:
            raise HTTPException(404, "Tâche inconnue")
        return {k: v for k, v in job.items() if k != "result" or job["state"] == "done"}

    @app.delete("/jobs/{job_id}", dependencies=[Depends(auth)])
    def forget(job_id: str):
        jobs.pop(job_id, None)
        return {"ok": True}

    return app
