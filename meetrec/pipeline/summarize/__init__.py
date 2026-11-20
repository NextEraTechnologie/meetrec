from __future__ import annotations

from ...config import SECRET_ANTHROPIC, SECRET_OPENAI, Settings, get_secret
from .base import LLM, LLMError, summarize_meeting, translate_to_french


def make_llm(settings: Settings, role: str = "main") -> LLM | None:
    """Renvoie le moteur configuré, ou None si le compte rendu est désactivé.

    role : "main" (compte rendu, lecture des captures) ou "fast" (traduction, correction) : pour ce second
    rôle, `llm_fast_model` remplace le modèle principal quand il est renseigné.
    """
    if settings.llm_engine == "none":
        return None
    fast = settings.llm_fast_model.strip() if role == "fast" else ""
    if settings.llm_engine == "ollama":
        from .ollama import OllamaLLM

        llm = OllamaLLM(settings.ollama_url, fast or settings.ollama_model)
        llm.max_prompt_chars = min(settings.llm_max_prompt_chars, 40000)  # contexte Ollama : 16 384 jetons
        return llm
    if settings.llm_engine == "openai":
        from .openai_compat import OpenAICompatLLM

        return OpenAICompatLLM(settings.openai_base_url, fast or settings.openai_model, get_secret(SECRET_OPENAI),
                               settings.llm_max_prompt_chars)
    if settings.llm_engine == "hermes":
        from .hermes import HermesLLM

        return HermesLLM(settings.hermes_path, settings.hermes_reasoning)
    from .claude import ClaudeLLM

    key = get_secret(SECRET_ANTHROPIC)
    if not key:
        raise LLMError("Clé API Anthropic manquante (Réglages → Compte rendu).")
    return ClaudeLLM(key, fast or settings.claude_model)


__all__ = ["LLM", "LLMError", "make_llm", "summarize_meeting", "translate_to_french"]
