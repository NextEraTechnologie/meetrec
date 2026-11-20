"""Séparation et empreintes des locuteurs avec sherpa-onnx, sur processeur.

Deux étapes :
1. `diarize` découpe la piste en tours de parole et les regroupe grossièrement par voix
   (volontairement trop de groupes plutôt que pas assez) ;
2. `refine` calcule une empreinte vocale par groupe sur tout son temps de parole, puis
   fusionne les groupes dont les empreintes se ressemblent. Une empreinte calculée sur
   plusieurs secondes est bien plus fiable que le regroupement initial, fait sur de
   courts fragments : c'est ce qui évite de couper en deux une personne qui change de langue.

Les modèles ONNX sont téléchargés une seule fois depuis les publications GitHub du
projet sherpa-onnx, dans %APPDATA%\\MeetRec\\models.
"""
from __future__ import annotations

import os
import tarfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import httpx
import numpy as np

from ..audio import RATE
from ..config import MODELS_DIR

_BASE = "https://github.com/k2-fsa/sherpa-onnx/releases/download"
SEGMENTATION_URL = f"{_BASE}/speaker-segmentation-models/sherpa-onnx-pyannote-segmentation-3-0.tar.bz2"
SEGMENTATION_DIR = "sherpa-onnx-pyannote-segmentation-3-0"
EMBEDDING_BASE_URL = f"{_BASE}/speaker-recongition-models"  # « recongition » : faute d'origine du dépôt
EMBEDDING_FILE = "3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx"

MAX_SPEECH_PER_VOICE = 60.0  # secondes de parole utilisées pour l'empreinte d'un locuteur
MIN_TURN = 0.5               # tours plus courts ignorés pour l'empreinte (trop peu de voix)


@dataclass
class Turn:
    start: float
    end: float
    speaker: int


def _threads() -> int:
    if os.environ.get("MEETREC_THREADS", "").isdigit():  # serveur : fixer le nombre de coeurs utilisés
        return max(1, int(os.environ["MEETREC_THREADS"]))
    return max(1, min(8, (os.cpu_count() or 4) - 2))


def _download(url: str, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    with httpx.stream("GET", url, follow_redirects=True, timeout=httpx.Timeout(120.0, connect=20.0)) as resp:
        resp.raise_for_status()
        with open(tmp, "wb") as f:
            for chunk in resp.iter_bytes(1 << 16):
                f.write(chunk)
    tmp.replace(dest)


def ensure_models(embedding_file: str = EMBEDDING_FILE) -> tuple[Path, Path]:
    seg = MODELS_DIR / SEGMENTATION_DIR / "model.onnx"
    emb = MODELS_DIR / embedding_file
    if not seg.exists():
        archive = MODELS_DIR / "segmentation.tar.bz2"
        _download(SEGMENTATION_URL, archive)
        with tarfile.open(archive, "r:bz2") as tar:
            tar.extractall(MODELS_DIR, filter="data")
        archive.unlink(missing_ok=True)
    if not emb.exists():
        _download(f"{EMBEDDING_BASE_URL}/{embedding_file}", emb)
    return seg, emb


def diarize(audio: np.ndarray, progress: Callable[[float], None] | None = None, threshold: float = 0.5,
            embedding_file: str = EMBEDDING_FILE) -> list[Turn]:
    """Renvoie les tours de parole de la piste (float32 mono 16 kHz), triés par début."""
    import sherpa_onnx

    seg, emb = ensure_models(embedding_file)
    config = sherpa_onnx.OfflineSpeakerDiarizationConfig(
        segmentation=sherpa_onnx.OfflineSpeakerSegmentationModelConfig(
            pyannote=sherpa_onnx.OfflineSpeakerSegmentationPyannoteModelConfig(model=str(seg)),
            num_threads=_threads(),
        ),
        embedding=sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=str(emb), num_threads=_threads()),
        clustering=sherpa_onnx.FastClusteringConfig(num_clusters=-1, threshold=threshold),
        min_duration_on=0.3,
        min_duration_off=0.5,
    )
    if not config.validate():
        raise RuntimeError("Configuration de diarisation invalide (modèles manquants ?)")
    sd = sherpa_onnx.OfflineSpeakerDiarization(config)
    assert sd.sample_rate == RATE

    def on_progress(done: int, total: int) -> int:
        if progress and total:
            progress(done / total)
        return 0

    result = sd.process(np.ascontiguousarray(audio, dtype=np.float32), callback=on_progress).sort_by_start_time()
    return [Turn(float(r.start), float(r.end), int(r.speaker)) for r in result]


# --- empreintes vocales ---

def normalize(vector: np.ndarray) -> np.ndarray:
    vector = np.asarray(vector, dtype=np.float32)
    norm = float(np.linalg.norm(vector))
    return vector / norm if norm > 0 else vector


def similarity(a: np.ndarray, b: np.ndarray) -> float:
    """Similarité cosinus de deux empreintes normalisées (1 = même voix, proche de 0 = voix sans rapport)."""
    return float(np.dot(normalize(a), normalize(b)))


class VoiceEmbedder:
    """Calcule l'empreinte vocale d'un extrait audio."""

    def __init__(self, embedding_file: str = EMBEDDING_FILE):
        import sherpa_onnx

        _seg, emb = ensure_models(embedding_file)
        config = sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=str(emb), num_threads=_threads())
        self._extractor = sherpa_onnx.SpeakerEmbeddingExtractor(config)
        self.model = embedding_file

    def embed(self, audio: np.ndarray) -> np.ndarray | None:
        if len(audio) < RATE * MIN_TURN:
            return None
        stream = self._extractor.create_stream()
        stream.accept_waveform(RATE, np.ascontiguousarray(audio, dtype=np.float32))
        stream.input_finished()
        if not self._extractor.is_ready(stream):
            return None
        return normalize(np.array(self._extractor.compute(stream), dtype=np.float32))


def speech_of(audio: np.ndarray, turns: list[Turn], speaker: int, limit: float = MAX_SPEECH_PER_VOICE) -> np.ndarray:
    """Parole d'un locuteur mise bout à bout, en commençant par ses tours les plus longs."""
    own = sorted((t for t in turns if t.speaker == speaker and t.end - t.start >= MIN_TURN),
                 key=lambda t: t.end - t.start, reverse=True)
    pieces, total = [], 0.0
    for t in own:
        if total >= limit:
            break
        pieces.append(audio[int(t.start * RATE) : int(t.end * RATE)])
        total += t.end - t.start
    return np.concatenate(pieces) if pieces else np.zeros(0, dtype=np.float32)


def merge_voices(voices: dict[int, np.ndarray], seconds: dict[int, float], threshold: float) -> dict[int, int]:
    """Fusionne les groupes dont les empreintes se ressemblent à plus de `threshold`.

    Renvoie {ancien numéro : numéro conservé}. Les deux groupes les plus proches sont réunis
    en premier, et l'empreinte réunie est la moyenne pondérée par le temps de parole.
    """
    voices = {k: normalize(v) for k, v in voices.items()}
    weight = {k: max(seconds.get(k, 0.0), 1e-3) for k in voices}
    mapping = {k: k for k in voices}
    while len(voices) > 1:
        keys = sorted(voices)
        best, pair = threshold, None
        for i, a in enumerate(keys):
            for b in keys[i + 1 :]:
                s = float(np.dot(voices[a], voices[b]))
                if s > best:
                    best, pair = s, (a, b)
        if pair is None:
            break
        a, b = pair
        keep, drop = (a, b) if weight[a] >= weight[b] else (b, a)
        voices[keep] = normalize(voices[keep] * weight[keep] + voices[drop] * weight[drop])
        weight[keep] += weight[drop]
        del voices[drop], weight[drop]
        for k, v in mapping.items():
            if v == drop:
                mapping[k] = keep
    return mapping


def adaptive_threshold(sims: list[float], floor: float, min_gap: float = 0.2) -> float:
    """Seuil de fusion adapté à la réunion, jamais inférieur à `floor`.

    Dans une salle, l'acoustique commune rapproche toutes les voix : deux personnes différentes
    peuvent se ressembler à 0,6, bien au-dessus du seuil mesuré sur des voix proches du micro.
    Si les ressemblances entre groupes forment deux familles nettes (même voix / voix différentes),
    le seuil est placé entre les deux ; sinon on garde `floor`.
    """
    s = sorted(sims)
    if len(s) < 6:
        return floor
    best, cut = 0.0, None
    for i in range(1, len(s)):
        low, high = s[:i], s[i:]
        gap = sum(high) / len(high) - sum(low) / len(low)
        score = len(low) * len(high) * gap * gap
        if score > best:
            best, cut = score, i
    if cut is None:
        return floor
    low, high = s[:cut], s[cut:]
    if sum(high) / len(high) - sum(low) / len(low) < min_gap:
        return floor
    return max(floor, (s[cut - 1] + s[cut]) / 2)


def group_voices(voices: dict[int, np.ndarray], seconds: dict[int, float], floor: float) -> dict[int, int]:
    """Réunit les groupes d'une même voix. Renvoie {ancien numéro : numéro conservé}.

    Les groupes qui ont assez parlé pour avoir une empreinte fiable définissent les locuteurs,
    avec un seuil adapté à la réunion ; les petits groupes sont ensuite rattachés au locuteur le
    plus ressemblant. Les réunir tous ensemble d'emblée ferait des petits groupes, à l'empreinte
    floue, des ponts entre des personnes différentes.
    """
    voices = {k: normalize(v) for k, v in voices.items()}
    total = sum(seconds.get(k, 0.0) for k in voices)
    limit = min(10.0, max(2.0, 0.03 * total))
    big = [k for k in voices if seconds.get(k, 0.0) >= limit]
    if len(big) < 2:
        return merge_voices(voices, seconds, floor)
    sims = [float(np.dot(voices[a], voices[b])) for i, a in enumerate(big) for b in big[i + 1 :]]
    mapping = merge_voices({k: voices[k] for k in big}, seconds, adaptive_threshold(sims, floor))
    weight: dict[int, float] = {}
    centre: dict[int, np.ndarray] = {}
    for k, kept in mapping.items():
        w = max(seconds.get(k, 0.0), 1e-3)
        centre[kept] = centre.get(kept, 0.0) + voices[k] * w
        weight[kept] = weight.get(kept, 0.0) + w
    centre = {k: normalize(v) for k, v in centre.items()}
    for k in voices:
        if k not in mapping:
            mapping[k] = max(centre, key=lambda c: float(np.dot(voices[k], centre[c])))
    return mapping


def match_voices(voices: dict[str, np.ndarray], known: list[tuple[str, np.ndarray]], threshold: float) -> dict[str, str]:
    """Associe chaque locuteur à la voix connue la plus ressemblante, au-delà de `threshold`.

    Une voix connue ne nomme qu'un seul locuteur par réunion, et inversement : les paires les
    plus ressemblantes sont servies en premier. Renvoie {clé du locuteur : nom}.
    """
    pairs = sorted(
        ((similarity(emb, ref), key, name) for key, emb in voices.items() for name, ref in known),
        key=lambda p: p[0], reverse=True,
    )
    result: dict[str, str] = {}
    used: set[str] = set()
    for score, key, name in pairs:
        if score < threshold:
            break
        if key not in result and name not in used:
            result[key] = name
            used.add(name)
    return result


def _closest_in_time(turns: list[Turn], speaker: int, mapping: dict[int, int]) -> int:
    """Locuteur connu dont un tour est le plus proche dans le temps de ceux de `speaker`."""
    own = [t for t in turns if t.speaker == speaker]
    best, found = float("inf"), speaker
    for t in turns:
        if t.speaker not in mapping:
            continue
        for o in own:
            gap = max(t.start - o.end, o.start - t.end, 0.0)
            if gap < best:
                best, found = gap, mapping[t.speaker]
    return found


def refine(audio: np.ndarray, turns: list[Turn], embedder: VoiceEmbedder,
           merge_threshold: float) -> tuple[list[Turn], dict[int, np.ndarray]]:
    """Fusionne les groupes d'une même voix. Renvoie (tours renumérotés, empreinte de chaque locuteur)."""
    seconds: dict[int, float] = {}
    for t in turns:
        seconds[t.speaker] = seconds.get(t.speaker, 0.0) + (t.end - t.start)
    voices: dict[int, np.ndarray] = {}
    for speaker in seconds:
        emb = embedder.embed(speech_of(audio, turns, speaker))
        if emb is not None:
            voices[speaker] = emb
    mapping = group_voices(voices, seconds, merge_threshold)
    # Un groupe sans empreinte (trop peu de parole) ne fait pas un locuteur à lui seul :
    # il rejoint le locuteur qui parle au plus près de lui
    if mapping:
        known = dict(mapping)
        for speaker in seconds:
            if speaker not in known:
                mapping[speaker] = _closest_in_time(turns, speaker, known)
    merged = [Turn(t.start, t.end, mapping.get(t.speaker, t.speaker)) for t in turns]
    final: dict[int, np.ndarray] = {}
    for speaker in sorted(set(mapping.values())):
        emb = embedder.embed(speech_of(audio, merged, speaker))
        if emb is not None:
            final[speaker] = emb
    return merged, final
