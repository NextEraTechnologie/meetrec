"""Compte rendu via l'API Claude (SDK officiel Anthropic)."""
from __future__ import annotations

import anthropic

from .base import LLMError

# Modèles qui acceptent le repli côté serveur en cas de refus d'un classifieur de sécurité
_FALLBACK_MODELS = {"claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5", "claude-fable-5-2", "claude-fable-5-1"}
_FALLBACK_BETA = "server-side-fallback-2026-07-01"


class ClaudeLLM:
    def __init__(self, api_key: str, model: str = "claude-opus-5-5"):
        self.client = anthropic.Anthropic(api_key=api_key)
        self.model = model
        self.name = f"claude:{model}"

    def complete(self, system: str, user: str) -> str:
        kwargs = dict(
            model=self.model,
            max_tokens=32000,
            system=system,
            messages=[{"role": "user", "content": user}],
        )
        try:
            # Flux continu : une longue transcription peut dépasser le délai d'une requête simple
            if self.model in _FALLBACK_MODELS:
                stream_cm = self.client.beta.messages.stream(betas=[_FALLBACK_BETA], fallbacks="default", **kwargs)
            else:
                stream_cm = self.client.messages.stream(**kwargs)
            with stream_cm as stream:
                message = stream.get_final_message()
        except anthropic.AuthenticationError as exc:
            raise LLMError("Clé API Anthropic invalide.") from exc
        except anthropic.PermissionDeniedError as exc:
            raise LLMError("La clé API Anthropic n'a pas accès à ce modèle.") from exc
        except anthropic.NotFoundError as exc:
            raise LLMError(f"Modèle Claude introuvable : {self.model}") from exc
        except anthropic.RateLimitError as exc:
            raise LLMError("Limite de débit de l'API Claude atteinte ; relancez le compte rendu plus tard.") from exc
        except anthropic.APIStatusError as exc:
            raise LLMError(f"Erreur de l'API Claude ({exc.status_code}) : {exc.message}") from exc
        except anthropic.APIConnectionError as exc:
            raise LLMError("API Claude injoignable (connexion Internet ?).") from exc
        if message.stop_reason == "refusal":
            raise LLMError("Claude a refusé de traiter cette transcription.")
        text = "".join(block.text for block in message.content if block.type == "text")
        if message.stop_reason == "max_tokens":
            text += "\n\n*(Réponse tronquée : limite de longueur atteinte.)*"
        return text
