"""Compte rendu via un modèle local servi par Ollama."""
from __future__ import annotations

import httpx

from .base import LLMError


class OllamaLLM:
    def __init__(self, base_url: str = "http://localhost:11434", model: str = "qwen2.5:7b"):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.name = f"ollama:{model}"

    def complete(self, system: str, user: str) -> str:
        payload = {
            "model": self.model,
            "stream": False,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "options": {"num_ctx": 16384},
        }
        try:
            resp = httpx.post(f"{self.base_url}/api/chat", json=payload, timeout=httpx.Timeout(1800.0, connect=5.0))
        except httpx.ConnectError as exc:
            raise LLMError(f"Ollama injoignable sur {self.base_url} (est-il lancé ?).") from exc
        except httpx.HTTPError as exc:
            raise LLMError(f"Erreur Ollama : {exc}") from exc
        if resp.status_code == 404:
            raise LLMError(f"Modèle Ollama introuvable : {self.model} (ollama pull {self.model}).")
        if resp.status_code >= 400:
            raise LLMError(f"Erreur Ollama ({resp.status_code}) : {resp.text[:200]}")
        return resp.json().get("message", {}).get("content", "")
