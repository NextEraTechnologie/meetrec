from __future__ import annotations

from ...config import MODELS_DIR, SECRET_CLOUD_STT, Settings, get_secret
from .base import Segment, Transcriber, TranscriptionError


DEFAULT_DARIJA_MODEL = MODELS_DIR / "whisper-medium-darija-combined-ct2"


def make_transcriber(settings: Settings) -> Transcriber:
    if settings.stt_engine == "cloud":
        from .cloud_openai import OpenAICompatibleTranscriber

        key = get_secret(SECRET_CLOUD_STT)
        if not key:
            raise TranscriptionError("Clé API cloud manquante (Réglages → Transcription).")
        return OpenAICompatibleTranscriber(settings.cloud_base_url, settings.cloud_model, key)
    from .local_whisper import LocalWhisperTranscriber

    darija = settings.darija_model
    if not darija and (DEFAULT_DARIJA_MODEL / "model.bin").exists():
        darija = str(DEFAULT_DARIJA_MODEL)  # modèle spécialisé installé : utilisé d'office pour les passages en darija
    return LocalWhisperTranscriber(settings.whisper_model, settings.whisper_device, settings.languages, darija)


__all__ = ["Segment", "Transcriber", "TranscriptionError", "make_transcriber"]
