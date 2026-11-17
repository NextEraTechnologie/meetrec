"""Traduction locale vers le français (modèle NLLB-200 via CTranslate2), sans clé API.

Sert de solution de repli quand aucun LLM n'est configuré : le résultat est moins bon
qu'avec Claude, surtout sur du darija mal transcrit, mais la sortie est en français.
Le modèle (licence CC-BY-NC, usage non commercial) doit être présent dans
%APPDATA%\\MeetRec\\models\\nllb-200-distilled-600M-ct2 — voir le README pour le créer.
"""
from __future__ import annotations

from typing import Callable, Sequence

from ..config import MODELS_DIR

MODEL_DIR = MODELS_DIR / "nllb-200-distilled-600M-ct2"
CODES = {"ar": "ary_Arab", "en": "eng_Latn", "fr": "fra_Latn", "es": "spa_Latn"}
TARGET = "fra_Latn"


def available() -> bool:
    return (MODEL_DIR / "model.bin").exists() and (MODEL_DIR / "tokenizer.json").exists()


class LocalTranslator:
    name = "nllb-200 (local)"

    def __init__(self) -> None:
        import ctranslate2
        from tokenizers import Tokenizer

        self._translator = ctranslate2.Translator(str(MODEL_DIR), device="cpu", compute_type="int8")
        self._tokenizer = Tokenizer.from_file(str(MODEL_DIR / "tokenizer.json"))

    def translate(self, texts: Sequence[str], source: str, progress: Callable[[float], None] | None = None) -> list[str]:
        src = CODES.get(source)
        if src is None:
            raise ValueError(f"Langue source non prise en charge : {source}")
        out: list[str] = []
        batch = 16
        for i in range(0, len(texts), batch):
            chunk = texts[i : i + batch]
            sources = [[src, *self._tokenizer.encode(t, add_special_tokens=False).tokens, "</s>"] for t in chunk]
            results = self._translator.translate_batch(
                sources, target_prefix=[[TARGET]] * len(chunk), beam_size=4,
                max_decoding_length=256, repetition_penalty=1.2, no_repeat_ngram_size=4,
            )
            for r in results:
                tokens = [t for t in r.hypotheses[0] if t not in (TARGET, "</s>")]
                ids = [self._tokenizer.token_to_id(t) for t in tokens]
                out.append(self._tokenizer.decode([i for i in ids if i is not None]).strip())
            if progress:
                progress(min(1.0, (i + batch) / max(len(texts), 1)))
        return out
