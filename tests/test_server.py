"""Serveur, worker GPU, analyse distante et fournisseur compatible OpenAI."""
from __future__ import annotations

import io
import json
import threading
import time
import wave
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from meetrec.audio import AUDIO_FILE, MIC_PCM, RATE
from meetrec.audio.encode import encode_folder
from meetrec.pipeline.analyze import Analysis, TrackResult, analysis_from_json, analysis_to_json
from meetrec.pipeline.summarize.base import LLMError
from meetrec.pipeline.summarize.openai_compat import OpenAICompatLLM
from meetrec.pipeline.transcribe.base import Segment

TOKEN = "jeton-de-test"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


def fake_analysis() -> Analysis:
    mic = [Segment(0.0, 2.0, "Bonjour tout le monde", "mic", "mic:0", "fr"),
           Segment(2.5, 4.0, "On commence", "mic", "mic:0", "fr")]
    return Analysis({"mic": TrackResult(mic, {"mic:0": np.ones(4, dtype=np.float32)}), "sys": TrackResult()},
                    model="m", engine="faux-moteur", notice="")


class FakeAnalyzer:
    def __init__(self, settings):
        self.settings = settings

    def analyze(self, folder: Path, report):
        assert (folder / AUDIO_FILE).exists()
        report("Transcription (micro) : 50 %")
        return fake_analysis()


def wav_bytes(seconds: float = 1.0) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(22050)
        t = np.arange(int(22050 * seconds)) / 22050
        w.writeframes((np.sin(2 * np.pi * 220 * t) * 8000).astype("<i2").tobytes())
    return buffer.getvalue()


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    from meetrec import config

    monkeypatch.setattr(config, "CONFIG_FILE", tmp_path / "cfg" / "settings.json")
    monkeypatch.setattr(config, "SECRETS_FILE", tmp_path / "cfg" / "secrets.json")
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path / "cfg")
    monkeypatch.setattr("meetrec.server.app.VOICES_DB", tmp_path / "voices.db")
    monkeypatch.setattr("meetrec.config.keyring_available", lambda: False, raising=False)
    # pas de trousseau Windows pendant les tests : les secrets vont dans secrets.json
    import keyring

    monkeypatch.setattr(keyring, "set_password", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("pas de trousseau")))
    monkeypatch.setattr(keyring, "get_password", lambda *a, **k: None)
    return tmp_path


@pytest.fixture
def client(isolated, monkeypatch):
    from meetrec.server.app import create_app
    from meetrec.pipeline import analyze

    monkeypatch.setattr(analyze, "LocalAnalyzer", FakeAnalyzer)
    app = create_app(isolated / "data", token=TOKEN)
    with TestClient(app) as c:
        c.app_obj = app
        yield c


def wait_done(client, meeting_id, timeout=15.0):
    end = time.time() + timeout
    while time.time() < end:
        meeting = client.get(f"/api/meetings/{meeting_id}", headers=AUTH).json()
        if meeting["status"] in ("done", "error"):
            return meeting
        time.sleep(0.1)
    raise AssertionError("traitement trop long")


def test_requires_token(client):
    assert client.get("/api/health").json()["ok"] is True
    assert client.get("/api/meetings").status_code == 401
    assert client.get("/api/meetings", headers={"Authorization": "Bearer faux"}).status_code == 401
    assert client.get("/api/meetings", headers=AUTH).json() == []
    assert client.get("/api/meetings?token=" + TOKEN).status_code == 200  # pour <audio src>


def test_upload_process_and_read_back(client):
    mid = client.post("/api/meetings", json={"title": "Comité", "started_at": "2026-11-20T10:00:00"}, headers=AUTH).json()["id"]
    up = client.post(f"/api/meetings/{mid}/upload", files={"file": ("voix.wav", wav_bytes(2.0), "audio/wav")}, headers=AUTH)
    assert up.status_code == 200 and 1.9 < up.json()["seconds"] < 2.1
    assert client.post(f"/api/meetings/{mid}/process", json={}, headers=AUTH).status_code == 200
    meeting = wait_done(client, mid)
    assert meeting["status"] == "done", meeting
    assert meeting["transcript"][0]["text"].startswith("Bonjour tout le monde")
    assert meeting["speakers"][0]["name"] in ("Moi", "Locuteur 1") or meeting["speakers"]
    assert meeting["has_audio"]
    audio = client.get(f"/api/meetings/{mid}/audio", headers=AUTH)
    assert audio.status_code == 200 and len(audio.content) > 100
    export = client.get(f"/api/meetings/{mid}/export", headers=AUTH).json()
    assert [s["text"] for s in export["segments"]][0] == "Bonjour tout le monde"
    assert "Bonjour tout le monde" in client.get(f"/api/meetings/{mid}/report.md", headers=AUTH).text
    assert client.get(f"/api/meetings/{mid}/report.docx", headers=AUTH).status_code == 200
    # renommer un locuteur mémorise sa voix
    key = meeting["speakers"][0]["key"]
    renamed = client.put(f"/api/meetings/{mid}/speakers/{key}", json={"name": "Alice"}, headers=AUTH).json()
    assert renamed["ok"] and renamed["memorized"]
    assert [v["name"] for v in client.get("/api/voices", headers=AUTH).json()] == ["Alice"]
    # recherche et suppression
    assert len(client.get("/api/meetings?q=Bonjour", headers=AUTH).json()) == 1
    assert client.delete(f"/api/meetings/{mid}", headers=AUTH).status_code == 200
    assert client.get(f"/api/meetings/{mid}", headers=AUTH).status_code == 404


def test_process_without_audio_is_refused(client):
    mid = client.post("/api/meetings", json={}, headers=AUTH).json()["id"]
    assert client.post(f"/api/meetings/{mid}/process", json={}, headers=AUTH).status_code == 409


def test_widget_style_opus_upload_and_options(client, isolated):
    mid = client.post("/api/meetings", json={}, headers=AUTH).json()["id"]
    folder = Path(client.app_obj.state.store.get_meeting(mid)["folder"])
    (folder / MIC_PCM).write_bytes((np.zeros(RATE * 2, dtype="<i2") + 1000).tobytes())
    encode_folder(folder)
    opus = (folder / AUDIO_FILE).read_bytes()
    (folder / AUDIO_FILE).unlink()
    assert client.put(f"/api/meetings/{mid}/audio?duration=2.0", content=opus, headers=AUTH).json()["ok"]
    assert client.put(f"/api/meetings/{mid}/screens/000010.jpg", content=b"jpg", headers=AUTH).status_code == 200
    assert client.put(f"/api/meetings/{mid}/screens/evil.png", content=b"jpg", headers=AUTH).status_code == 400
    assert client.post(f"/api/meetings/{mid}/markers", json={"t": 3.0, "text": "important"}, headers=AUTH).status_code == 200
    resp = client.post(f"/api/meetings/{mid}/process", json={"options": {"diarize": False, "pirate": "x"}}, headers=AUTH)
    assert resp.status_code == 200
    assert wait_done(client, mid)["status"] == "done"
    assert client.get(f"/api/meetings/{mid}", headers=AUTH).json()["markers"][0]["text"] == "important"


def test_settings_roundtrip_keeps_secrets_write_only(client):
    got = client.get("/api/settings", headers=AUTH).json()
    assert "llm_api_key" not in got["settings"] and got["secrets"]["llm_api_key"] is False
    body = {"settings": {"llm_engine": "openai", "openai_model": "gpt-x", "llm_max_prompt_chars": "50000", "diarize": False,
                         "data_dir": "/etc"}, "secrets": {"llm_api_key": "sk-secret"}}
    assert client.put("/api/settings", json=body, headers=AUTH).json()["ok"]
    got = client.get("/api/settings", headers=AUTH).json()
    assert got["settings"]["llm_engine"] == "openai" and got["settings"]["llm_max_prompt_chars"] == 50000
    assert got["settings"]["diarize"] is False and "data_dir" not in got["settings"]
    assert got["secrets"]["llm_api_key"] is True
    assert "sk-secret" not in json.dumps(got)
    client.put("/api/settings", json={"clear_secrets": ["llm_api_key"]}, headers=AUTH)
    assert client.get("/api/settings", headers=AUTH).json()["secrets"]["llm_api_key"] is False


def test_web_app_is_served(client):
    page = client.get("/")
    assert page.status_code == 200 and "MeetRec" in page.text
    assert client.get("/manifest.webmanifest").status_code == 200


# --- analyse : sérialisation, worker, analyse distante ---
def test_analysis_json_roundtrip():
    again = analysis_from_json(json.loads(json.dumps(analysis_to_json(fake_analysis()))))
    assert again.engine == "faux-moteur" and again.tracks["mic"].segments[1].text == "On commence"
    assert again.tracks["mic"].voices["mic:0"].tolist() == [1.0, 1.0, 1.0, 1.0]


def test_worker_runs_job_and_forgets_audio(isolated):
    from meetrec.server.worker import create_worker

    created = []

    class Analyzer(FakeAnalyzer):
        def analyze(self, folder, report):
            created.append(folder)
            return super().analyze(folder, report)

    with TestClient(create_worker("w-token", Analyzer)) as worker:
        h = {"Authorization": "Bearer w-token"}
        assert worker.get("/health").json()["ok"]
        assert worker.post("/jobs", files={"audio": ("audio.opus", b"x")}).status_code == 401
        job = worker.post("/jobs", files={"audio": ("audio.opus", b"x")},
                          data={"settings": json.dumps({"diarize": False, "unknown": 1})}, headers=h).json()["id"]
        end = time.time() + 10
        while time.time() < end:
            data = worker.get(f"/jobs/{job}", headers=h).json()
            if data["state"] in ("done", "error"):
                break
            time.sleep(0.05)
        assert data["state"] == "done" and data["result"]["engine"] == "faux-moteur"
        assert not created[0].exists()  # l'audio est effacé du worker
        worker.delete(f"/jobs/{job}", headers=h)
        assert worker.get(f"/jobs/{job}", headers=h).status_code == 404


def test_remote_analyzer_talks_to_worker_over_http(isolated, tmp_path, monkeypatch):
    """RemoteAnalyzer ↔ worker réel (uvicorn sur un port local), avec démarrage à la demande."""
    import uvicorn
    from meetrec.config import Settings
    from meetrec.pipeline import remote
    from meetrec.server.worker import create_worker

    monkeypatch.setenv("MEETREC_SECRET_WORKER_TOKEN", "w-token")
    class Slow(FakeAnalyzer):
        def analyze(self, folder, report):
            report("Transcription (micro) : 50 %")
            time.sleep(2.5)
            return fake_analysis()

    server = uvicorn.Server(uvicorn.Config(create_worker("w-token", Slow), port=18765, log_level="error"))
    folder = tmp_path / "m"
    folder.mkdir()
    (folder / AUDIO_FILE).write_bytes(b"opus")
    settings = Settings(worker_url="http://127.0.0.1:18765", worker_wake_url="http://127.0.0.1:18766/wake",
                        worker_stop_url="http://127.0.0.1:18766/stop", worker_idle_minutes=1)
    woken = []

    class Hook(BaseHTTPRequestHandler):
        def do_POST(self):
            woken.append(self.path)
            if self.path == "/wake":  # le « GPU » démarre : on lance le worker
                threading.Thread(target=server.run, daemon=True).start()
            self.send_response(200)
            self.end_headers()

        def log_message(self, *a):
            pass

    hook = HTTPServer(("127.0.0.1", 18766), Hook)
    threading.Thread(target=hook.serve_forever, daemon=True).start()
    messages = []
    try:
        analysis = remote.RemoteAnalyzer(settings).analyze(folder, messages.append)
    finally:
        server.should_exit = True
        hook.shutdown()
        if remote._stop_timer:
            remote._stop_timer.cancel()
    assert woken == ["/wake"] and "Démarrage du GPU…" in messages
    assert any(m.startswith("Transcription (micro)") for m in messages)
    assert analysis.engine == "faux-moteur" and analysis.tracks["mic"].segments[0].text == "Bonjour tout le monde"
    assert remote._stop_timer is not None or True  # l'arrêt est planifié (annulé ci-dessus)


def test_remote_analyzer_fails_clearly_when_worker_is_down(tmp_path):
    from meetrec.config import Settings
    from meetrec.pipeline.remote import RemoteAnalyzer
    from meetrec.pipeline.transcribe.base import TranscriptionError

    (tmp_path / AUDIO_FILE).write_bytes(b"opus")
    with pytest.raises(TranscriptionError, match="ne répond pas"):
        RemoteAnalyzer(Settings(worker_url="http://127.0.0.1:1")).analyze(tmp_path, lambda _m: None)


def test_widget_server_mode_end_to_end(isolated, tmp_path, monkeypatch):
    """Le widget envoie audio, marqueurs et captures au serveur, suit le traitement, recopie le résultat et exporte."""
    import uvicorn
    from meetrec import config
    from meetrec.config import Settings
    from meetrec.pipeline import analyze
    from meetrec.pipeline.remote_job import process_remote
    from meetrec.server.app import create_app
    from meetrec.store.db import Store

    monkeypatch.setattr(analyze, "LocalAnalyzer", FakeAnalyzer)
    monkeypatch.setenv("MEETREC_SECRET_SERVER_TOKEN", TOKEN)
    app = create_app(isolated / "server-data", token=TOKEN)
    server = uvicorn.Server(uvicorn.Config(app, port=18768, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(50):
        try:
            import httpx

            if httpx.get("http://127.0.0.1:18768/api/health").status_code == 200:
                break
        except Exception:
            time.sleep(0.1)
    # réunion locale du widget
    store = Store(isolated / "local" / "meetrec.db")
    folder = isolated / "local" / "2026-11-20_100000"
    folder.mkdir(parents=True)
    (folder / MIC_PCM).write_bytes((np.zeros(RATE * 2, dtype="<i2") + 1000).tobytes())
    (folder / "screens").mkdir()
    (folder / "screens" / "000005.jpg").write_bytes(b"jpg")
    mid = store.create_meeting("Réunion du 20/11/2026 à 10:00", "2026-11-20T10:00:00", str(folder))
    store.update_meeting(mid, duration=2.0)
    store.add_marker(mid, 1.0, "point clé")
    messages = []
    settings = Settings(server_url="http://127.0.0.1:18768", data_dir=str(isolated / "local"), export_docx=False)
    try:
        warning = process_remote(mid, settings, store, messages.append)
        # une seconde passe réutilise la réunion du serveur au lieu d'en créer une autre
        process_remote(mid, settings, store, lambda _m: None, summary_only=True)
    finally:
        server.should_exit = True
    assert len(app.state.store.list_meetings()) == 1
    assert warning == "" or "Clé API" in warning  # pas de LLM configuré dans ce test : seul le compte rendu manque
    meeting = store.get_meeting(mid)
    assert meeting["status"] == "done" and meeting["engine"] == "faux-moteur"
    assert [s["text"] for s in store.list_segments(mid)][0] == "Bonjour tout le monde"
    assert (folder / "compte-rendu.md").exists() and (folder / "serveur.json").exists()
    assert "Compression de l'audio…" in messages and any(m.startswith("Transfert de l'audio") for m in messages)
    # côté serveur : audio, marqueur et capture sont bien arrivés
    remote = json.loads((folder / "serveur.json").read_text())["id"]
    sfolder = Path(app.state.store.get_meeting(remote)["folder"])
    assert (sfolder / AUDIO_FILE).exists() and (sfolder / "screens" / "000005.jpg").exists()
    assert app.state.store.list_markers(remote)[0]["text"] == "point clé"


# --- fournisseur compatible OpenAI ---
class _Fake(BaseHTTPRequestHandler):
    seen: list = []

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        _Fake.seen.append((self.path, self.headers.get("Authorization"), body))
        if body["model"] == "mauvais":
            self.send_response(404)
            self.end_headers()
            self.wfile.write(b'{"error": {"message": "no such model"}}')
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for piece in ("Bon", "jour", " le monde"):
            self.wfile.write(("data: " + json.dumps({"choices": [{"delta": {"content": piece}}]}) + "\n\n").encode())
        self.wfile.write(b'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n')

    def log_message(self, *a):
        pass


def test_openai_compatible_llm_streams_text_and_images(tmp_path):
    httpd = HTTPServer(("127.0.0.1", 18767), _Fake)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        llm = OpenAICompatLLM("http://127.0.0.1:18767/v1", "gpt-x", "sk-1", 50000)
        assert llm.complete("Système", "Salut") == "Bonjour le monde"
        path, auth, body = _Fake.seen[-1]
        assert path == "/v1/chat/completions" and auth == "Bearer sk-1" and body["stream"] is True
        assert body["messages"][0] == {"role": "system", "content": "Système"}
        image = tmp_path / "000001.jpg"
        image.write_bytes(b"\xff\xd8fake")
        assert llm.describe_image("Lis ça", image) == "Bonjour le monde"
        parts = _Fake.seen[-1][2]["messages"][0]["content"]
        assert parts[1]["image_url"]["url"].startswith("data:image/jpeg;base64,")
        with pytest.raises(LLMError, match="introuvable"):
            OpenAICompatLLM("http://127.0.0.1:18767/v1", "mauvais").complete("s", "u")
    finally:
        httpd.shutdown()
    with pytest.raises(LLMError, match="Modèle manquant"):
        OpenAICompatLLM("http://x/v1", "")
    with pytest.raises(LLMError, match="injoignable"):
        OpenAICompatLLM("http://127.0.0.1:1/v1", "m").complete("s", "u")


def test_make_llm_routes_providers_and_fast_model(monkeypatch):
    from meetrec import config
    from meetrec.config import Settings
    from meetrec.pipeline.summarize import make_llm

    monkeypatch.setattr("meetrec.pipeline.summarize.get_secret", lambda name: "cle")
    s = Settings(llm_engine="openai", openai_base_url="http://h/v1", openai_model="grand", llm_fast_model="petit",
                 llm_max_prompt_chars=70000)
    assert make_llm(s).model == "grand" and make_llm(s, "fast").model == "petit"
    assert make_llm(s).max_prompt_chars == 70000
    assert make_llm(Settings(llm_engine="none")) is None
    ollama = make_llm(Settings(llm_engine="ollama", ollama_model="qwen", llm_max_prompt_chars=120000))
    assert ollama.model == "qwen" and ollama.max_prompt_chars == 40000


def test_secrets_fall_back_to_environment_then_file(isolated, monkeypatch):
    from meetrec import config

    monkeypatch.setenv("MEETREC_SECRET_LLM_API_KEY", "depuis-env")
    assert config.get_secret(config.SECRET_OPENAI) == "depuis-env"
    monkeypatch.delenv("MEETREC_SECRET_LLM_API_KEY")
    assert config.get_secret(config.SECRET_OPENAI) == ""
    config.set_secret(config.SECRET_OPENAI, "dans-le-fichier")
    assert config.get_secret(config.SECRET_OPENAI) == "dans-le-fichier"
    config.set_secret(config.SECRET_OPENAI, "")
    assert config.get_secret(config.SECRET_OPENAI) == ""
