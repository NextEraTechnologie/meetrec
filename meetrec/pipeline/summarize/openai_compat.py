"""Compte rendu, traduction, correction et lecture d'images via n'importe quel serveur compatible OpenAI.

Une seule adresse + clé + nom de modèle couvrent : OpenAI, OpenRouter, Together, Groq, Mistral, DeepSeek,
et les modèles hébergés par soi-même (vLLM, LM Studio, llama.cpp, Ollama en mode /v1) sur le même serveur.
La réponse est lue en flux : une longue génération ne tombe pas sous le délai d'inactivité d'un proxy.
"""
from __future__ import annotations

import base64
import json
from pathlib import Path

import httpx

from .base import LLMError


class OpenAICompatLLM:
    def __init__(self, base_url: str, model: str, api_key: str = "", max_prompt_chars: int = 120000,
                 timeout: float = 1800.0):
        if not model:
            raise LLMError("Modèle manquant (Réglages → Compte rendu → modèle du fournisseur compatible OpenAI).")
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.max_prompt_chars = max_prompt_chars
        self.timeout = timeout
        self.name = f"openai:{model}"

    # --- appels ---
    def complete(self, system: str, user: str) -> str:
        return self._chat([{"role": "system", "content": system}, {"role": "user", "content": user}])

    def describe_image(self, prompt: str, image: Path) -> str:
        data = base64.b64encode(Path(image).read_bytes()).decode("ascii")
        mime = "image/png" if str(image).lower().endswith(".png") else "image/jpeg"
        content = [{"type": "text", "text": prompt},
                   {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{data}"}}]
        return self._chat([{"role": "user", "content": content}])

    def _chat(self, messages: list[dict]) -> str:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        payload = {"model": self.model, "messages": messages, "stream": True}
        parts: list[str] = []
        finish = ""
        try:
            with httpx.stream("POST", f"{self.base_url}/chat/completions", json=payload, headers=headers,
                              timeout=httpx.Timeout(self.timeout, connect=10.0)) as response:
                if response.status_code >= 400:
                    body = response.read().decode("utf-8", errors="replace")
                    raise self._error(response.status_code, body)
                for line in response.iter_lines():
                    if not line.startswith("data:"):
                        continue
                    chunk = line[5:].strip()
                    if chunk == "[DONE]":
                        break
                    try:
                        choice = json.loads(chunk)["choices"][0]
                    except (ValueError, KeyError, IndexError):
                        continue
                    parts.append((choice.get("delta") or {}).get("content") or "")
                    finish = choice.get("finish_reason") or finish
        except httpx.ConnectError as exc:
            raise LLMError(f"Fournisseur injoignable sur {self.base_url}.") from exc
        except httpx.HTTPError as exc:
            raise LLMError(f"Erreur du fournisseur : {exc}") from exc
        text = "".join(parts).strip()
        if not text:
            raise LLMError("Réponse vide du fournisseur.")
        if finish == "length":
            text += "\n\n*(Réponse tronquée : limite de longueur atteinte.)*"
        return text

    def _error(self, status: int, body: str) -> LLMError:
        try:
            detail = json.loads(body).get("error", {})
            detail = detail.get("message", body) if isinstance(detail, dict) else str(detail)
        except ValueError:
            detail = body
        detail = str(detail)[:300]
        if status in (401, 403):
            return LLMError(f"Clé API refusée par le fournisseur ({status}) : {detail}")
        if status == 404:
            return LLMError(f"Modèle ou adresse introuvable ({self.model} sur {self.base_url}) : {detail}")
        if status == 429:
            return LLMError("Limite de débit du fournisseur atteinte ; relancez plus tard.")
        return LLMError(f"Erreur du fournisseur ({status}) : {detail}")
