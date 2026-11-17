from __future__ import annotations

from ...config import SECRET_ANTHROPIC, Settings, get_secret
from .base import LLM, LLMError, summarize_meeting, translate_to_french


def make_llm(settings: Settings) -> LLM | None:
    """Renvoie le moteur configuré, ou None si le compte rendu est désactivé."""
    if settings.llm_engine == "none":
        return None
    if settings.llm_engine == "ollama":
        from .ollama import OllamaLLM

        return OllamaLLM(settings.ollama_url, settings.ollama_model)
    if settings.llm_engine == "hermes":
        from .hermes import HermesLLM

        return HermesLLM(settings.hermes_path, settings.hermes_reasoning)
    from .claude import ClaudeLLM

    key = get_secret(SECRET_ANTHROPIC)
    if not key:
        raise LLMError("Clé API Anthropic manquante (Réglages → Compte rendu).")
    return ClaudeLLM(key, settings.claude_model)


__all__ = ["LLM", "LLMError", "make_llm", "summarize_meeting", "translate_to_french"]
