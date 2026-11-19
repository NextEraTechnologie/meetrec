"""Transcription locale avec faster-whisper (GPU NVIDIA si disponible, sinon processeur).

Réunions multilingues : Whisper ne détecte la langue qu'une fois par fichier, et se met
à traduire (souvent vers l'anglais) quand la langue détectée n'est pas celle parlée.
L'audio est donc découpé aux silences, et chaque passage est transcrit dans la langue
autorisée la plus vraisemblable, toujours en mode « transcription », jamais « traduction ».
"""
from __future__ import annotations

import gc
import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import numpy as np

from ...audio import RATE
from .base import Progress, Segment, TranscriptionError, is_credit_line

_cuda_ready = False

# En dessous de ce seuil de confiance, la détection de langue de Whisper se trompe trop
# souvent (anglais avec accent pris pour de l'arabe, etc.) : on compare alors les langues.
SURE_PROBABILITY = 0.9
SHORT_PASSAGE = 1.0  # secondes : trop court pour décider, on garde la langue du passage précédent


def _add_cuda_dll_dirs() -> None:
    """Rend visibles les DLL cuBLAS/cuDNN installées par pip (paquets nvidia-*-cu12)."""
    global _cuda_ready
    if _cuda_ready:
        return
    _cuda_ready = True
    if getattr(sys, "frozen", False):  # version installée : les DLL CUDA sont livrées dans le dossier de l'application
        for bin_dir in (Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)) / "nvidia").glob("*/bin"):
            os.add_dll_directory(str(bin_dir))
            os.environ["PATH"] = f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}"
        return
    for pkg in ("nvidia.cublas", "nvidia.cudnn", "nvidia.cuda_nvrtc"):
        try:
            spec = importlib.util.find_spec(pkg)
        except (ImportError, ValueError):
            spec = None
        for loc in (spec.submodule_search_locations if spec else None) or []:
            bin_dir = Path(loc) / "bin"
            if bin_dir.is_dir():
                os.add_dll_directory(str(bin_dir))
                os.environ["PATH"] = f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}"


MIN_FREE_VRAM_MB = 1300          # en dessous, un modèle Whisper ne tient pas dans la mémoire GPU libre
COMFORTABLE_VRAM_MB = 2000


def free_vram_mb() -> int | None:
    """Mémoire GPU libre en Mo d'après nvidia-smi, ou None si elle n'est pas mesurable."""
    try:
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=10, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return int(result.stdout.strip().splitlines()[0])
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return None


def parse_languages(text: str) -> list[str]:
    langs = [p.strip().lower() for p in text.replace(";", ",").split(",") if p.strip()]
    return list(dict.fromkeys(langs)) or ["fr"]


def choose_language(scores: dict[str, float]) -> str:
    """Langue dont la transcription est la plus vraisemblable (log-probabilité moyenne la plus haute)."""
    return max(scores, key=scores.get)


def cut_at_quiet_points(piece: np.ndarray, target: float = 2.5, shortest: float = 1.5,
                        longest: float = 3.5, rate: int = RATE) -> list[int]:
    """Positions (en échantillons) où couper un passage en tranches de `shortest` à `longest` secondes.

    Chaque coupe tombe au creux d'énergie le plus proche de `target` : entre deux mots plutôt
    qu'au milieu d'un mot. Renvoie [0, …, len(piece)].
    """
    n = len(piece)
    if n <= longest * rate:
        return [0, n]
    frame = int(0.02 * rate)
    count = n // frame
    energy = np.sqrt((piece[: count * frame].reshape(count, frame).astype(np.float64) ** 2).mean(axis=1))
    energy = np.convolve(energy, np.ones(5) / 5, mode="same")
    floor = float(energy.max()) * 0.02 + 1e-9  # évite qu'un creux soit « gratuit » quelle que soit sa position
    cuts, pos = [0], 0
    while n - pos > longest * rate:
        first = (pos + int(shortest * rate)) // frame
        last = min((pos + int(longest * rate)) // frame, count - int(shortest * rate) // frame)
        if last <= first:
            break
        index = np.arange(first, last)
        distance = np.abs(index * frame - (pos + target * rate)) / rate
        cost = (energy[first:last] + floor) * (1.0 + 0.3 * distance)
        pos = int(index[int(np.argmin(cost))]) * frame
        cuts.append(pos)
    cuts.append(n)
    return cuts


def smooth_languages(decisions: list[tuple[str, float]], weak_margin: float = 0.08) -> list[str]:
    """Corrige une tranche isolée, décidée de justesse, coincée entre deux tranches d'une même autre langue."""
    languages = [d[0] for d in decisions]
    for i in range(1, len(decisions) - 1):
        before, after = languages[i - 1], decisions[i + 1][0]
        if before == after != decisions[i][0] and decisions[i][1] < weak_margin:
            languages[i] = before
    return languages


def group_stretches(cuts: list[int], languages: list[str]) -> list[tuple[int, int, str]]:
    """Réunit les tranches consécutives de même langue : [(début, fin, langue), …]."""
    out: list[tuple[int, int, str]] = []
    for (a, b), language in zip(zip(cuts, cuts[1:]), languages):
        if out and out[-1][2] == language:
            out[-1] = (out[-1][0], b, language)
        else:
            out.append((a, b, language))
    return out


def join_close_segments(segments: list[Segment], max_gap: float = 0.6, max_length: float = 30.0) -> list[Segment]:
    """Réunit les segments voisins de même langue et de même locuteur séparés par une simple respiration.

    Une phrase coupée en deux par le découpage aux silences se lit et se traduit mal. À appeler
    après l'attribution des locuteurs : réunir avant mélangerait deux personnes dans un segment.
    """
    out: list[Segment] = []
    for s in segments:
        last = out[-1] if out else None
        if (last and last.lang == s.lang and last.speaker == s.speaker and s.start - last.end <= max_gap
                and s.end - last.start <= max_length):
            last.text = f"{last.text} {s.text}"
            last.end = s.end
        else:
            out.append(Segment(s.start, s.end, s.text, track=s.track, speaker=s.speaker, lang=s.lang))
    return out


class LocalWhisperTranscriber:
    def __init__(self, model_name: str = "large-v3-turbo", device: str = "auto",
                 languages: str = "fr,en,ar", arabic_model: str = ""):
        self.model_name = model_name
        self.device = device
        self.languages = parse_languages(languages)
        self.arabic_model = arabic_model.strip()
        self._models: dict[str, object] = {}
        self._tokenizers: dict = {}
        self._on_gpu = False
        self.name = f"whisper-local:{model_name}"
        self._vram_checked = False
        self._use_cpu = False  # décidé au premier chargement si la mémoire GPU libre est insuffisante
        self.notice = ""  # avertissement à montrer à l'utilisateur (mémoire GPU insuffisante, etc.)
        self.trace: list | None = None  # diagnostic : mettre [] pour recueillir la langue de chaque tranche

    # --- chargement ---
    def _load(self, name: str, force_cpu: bool = False):
        from faster_whisper import WhisperModel

        if self._use_cpu:
            force_cpu = True
        if not force_cpu and self.device == "auto" and not self._vram_checked:
            # Mémoire GPU déjà prise par d'autres applications : au-delà, Windows déborde sur la
            # mémoire vive et la transcription devient des dizaines de fois plus lente que sur le processeur.
            # Mesuré une seule fois, avant le premier chargement : ensuite, la mémoire que nous venons
            # de libérer n'est pas rendue tout de suite au système et fausserait la mesure.
            self._vram_checked = True
            free = free_vram_mb()
            if free is not None and free < MIN_FREE_VRAM_MB:
                force_cpu = self._use_cpu = True
                self.notice = (f"Mémoire GPU presque pleine ({free} Mo libres) : transcription sur le processeur, "
                               "plus lente. Fermez des applications (navigateur, ChatGPT, WhatsApp…) pour l'accélérer.")
            elif free is not None and free < COMFORTABLE_VRAM_MB:
                self.notice = (f"Mémoire GPU juste ({free} Mo libres) : la transcription peut être ralentie. "
                               "Fermez des applications pour l'accélérer.")
        if not force_cpu and self.device in ("auto", "cuda"):
            _add_cuda_dll_dirs()
            try:
                model = WhisperModel(name, device="cuda", compute_type="int8_float16")
                self._on_gpu = True
                return model
            except Exception as exc:
                if self.device == "cuda":
                    raise TranscriptionError(f"GPU indisponible pour Whisper : {exc}") from exc
        self._on_gpu = False
        return WhisperModel(name, device="cpu", compute_type="int8")

    def _model(self, name: str, force_cpu: bool = False):
        if name not in self._models:
            self._models[name] = self._load(name, force_cpu)
            suffix = " + darija" if self.arabic_model else ""
            self.name = f"whisper-local:{self.model_name}{suffix} ({'GPU' if self._on_gpu else 'processeur'})"
        return self._models[name]

    # --- transcription d'un passage ---
    @staticmethod
    def _decode(model, piece: np.ndarray, language: str) -> tuple[list, float]:
        segments, _info = model.transcribe(
            piece, language=language, task="transcribe", vad_filter=False,
            condition_on_previous_text=False, beam_size=5,
        )
        kept, weight, total = [], 0.0, 0.0
        for s in segments:
            if not s.text.strip() or is_credit_line(s.text):
                continue
            if s.no_speech_prob > 0.6 and s.avg_logprob < -1.0:
                continue  # bruit pris pour de la parole
            kept.append(s)
            duration = max(s.end - s.start, 0.1)
            weight += duration
            total += s.avg_logprob * duration
        return kept, (total / weight if weight else float("-inf"))

    def _likelihood(self, model, encoded, language: str) -> float:
        """Log-probabilité moyenne de la transcription de la tranche si elle était dite dans `language`."""
        from faster_whisper.tokenizer import Tokenizer
        from faster_whisper.transcribe import get_suppressed_tokens

        key = (id(model), language)
        if key not in self._tokenizers:
            tokenizer = Tokenizer(model.hf_tokenizer, model.model.is_multilingual, task="transcribe", language=language)
            self._tokenizers[key] = (model.get_prompt(tokenizer, []), get_suppressed_tokens(tokenizer, [-1]))
        prompt, suppressed = self._tokenizers[key]
        result = model.model.generate(
            encoded, [prompt], beam_size=5, max_length=model.max_length, return_scores=True,
            suppress_blank=True, suppress_tokens=suppressed, max_initial_timestamp_index=50,
        )[0]
        length = len(result.sequences_ids[0])
        if length == 0:
            return float("-inf")
        return result.scores[0] * length / (length + 1)

    def _language_of(self, model, piece: np.ndarray, previous: str) -> tuple[str, float]:
        """Langue d'une tranche et marge de confiance (écart de vraisemblance avec la deuxième langue)."""
        allowed = self.languages
        if len(allowed) == 1:
            return allowed[0], float("inf")
        if len(piece) / RATE < SHORT_PASSAGE and previous:
            return previous, 0.0
        # L'encodeur (la partie coûteuse de Whisper) ne passe qu'une fois sur la tranche ; la détection
        # de langue puis l'essai de chaque langue réutilisent son résultat.
        from faster_whisper.audio import pad_or_trim

        encoded = model.encode(pad_or_trim(model.feature_extractor(piece)))
        probs = {token[2:-2]: prob for token, prob in model.model.detect_language(encoded)[0]}
        ranked = sorted(allowed, key=lambda code: probs.get(code, 0.0), reverse=True)
        if probs.get(ranked[0], 0.0) >= SURE_PROBABILITY:
            return ranked[0], float("inf")
        scores = {code: self._likelihood(model, encoded, code) for code in ranked}
        best = choose_language(scores)
        others = [v for code, v in scores.items() if code != best]
        return best, scores[best] - max(others)

    def _run(self, audio: np.ndarray, progress: Progress, force_cpu: bool = False) -> list[Segment]:
        from faster_whisper.vad import VadOptions, get_speech_timestamps

        main = self._model(self.model_name, force_cpu)
        passages = get_speech_timestamps(
            audio, VadOptions(min_silence_duration_ms=400, max_speech_duration_s=25, speech_pad_ms=200)
        )
        total = max(len(audio), 1)
        stretches: list[dict] = []
        previous = ""
        for p in passages:
            piece = audio[p["start"] : p["end"]]
            # 1. Une phrase peut mêler plusieurs langues sans pause : on la découpe en tranches
            #    courtes aux creux de la voix et on détermine la langue de chaque tranche.
            cuts = cut_at_quiet_points(piece)
            decisions = []
            for a, b in zip(cuts, cuts[1:]):
                language, margin = self._language_of(main, piece[a:b], previous)
                decisions.append((language, margin))
                previous = language
                if self.trace is not None:
                    self.trace.append(((p["start"] + a) / RATE, (p["start"] + b) / RATE, language, margin))
            languages = smooth_languages(decisions)
            # 2. Les tranches voisines de même langue sont réunies et transcrites d'un seul tenant,
            #    pour garder le contexte de la phrase.
            for a, b, language in group_stretches(cuts, languages):
                stretch = piece[a:b]
                item = {"offset": (p["start"] + a) / RATE, "audio": stretch, "language": language, "segments": None}
                if not (language == "ar" and self.arabic_model):
                    item["segments"] = self._decode(main, stretch, language)[0]
                stretches.append(item)
            progress(min(0.9 if self.arabic_model else 1.0, p["end"] / total))

        # 3. Darija : modèle spécialisé, nettement meilleur que Whisper générique sur ce dialecte.
        #    Les deux modèles ne tiennent pas ensemble dans 4 Go de mémoire GPU à côté des autres
        #    applications : on libère le premier avant de charger le second.
        deferred = [s for s in stretches if s["segments"] is None]
        if deferred:
            del main  # sans cela, cette variable garderait le modèle en mémoire malgré _release
            self._release(self.model_name)
            arabic = self._model(self.arabic_model, force_cpu)
            for i, item in enumerate(deferred, 1):
                item["segments"] = self._decode(arabic, item["audio"], "ar")[0]
                progress(0.9 + 0.1 * i / len(deferred))
            self._release(self.arabic_model)

        out: list[Segment] = []
        for item in stretches:
            length = len(item["audio"]) / RATE
            for s in item["segments"]:
                # Sans horodatage fiable, Whisper étend la fin du segment jusqu'à 30 s : on la borne
                start = min(float(s.start), max(length - 0.1, 0.0))
                end = min(max(float(s.end), start + 0.1), length)
                out.append(Segment(item["offset"] + start, item["offset"] + end, s.text.strip(), lang=item["language"]))
        progress(1.0)
        return out  # les phrases sont réunies plus tard, une fois les locuteurs attribués (voir job.py)

    def _release(self, name: str) -> None:
        model = self._models.pop(name, None)
        if model is not None:
            self._tokenizers.clear()
            try:
                model.model.unload_model()  # rend tout de suite la mémoire GPU, sans attendre le ramasse-miettes
            except Exception:
                pass
            del model
            gc.collect()

    def transcribe(self, audio: np.ndarray, progress: Progress) -> list[Segment]:
        try:
            return self._run(audio, progress)
        except RuntimeError as exc:
            # Bibliothèque CUDA manquante ou mémoire GPU insuffisante : on bascule sur le processeur
            if self._on_gpu and self.device == "auto":
                self._models.clear()
                return self._run(audio, progress, force_cpu=True)
            raise TranscriptionError(str(exc)) from exc

    def close(self) -> None:
        for name in list(self._models):
            self._release(name)
