"""Test de bout en bout sans micro : fabrique une réunion avec la synthèse vocale de Windows
(écrite dans des fichiers, rien n'est joué), puis lance le pipeline complet.

Usage : uv run python tools/e2e_synthetic.py [local|cloud]
Le compte rendu IA n'est lancé que si une clé est configurée dans les réglages.
"""
import subprocess
import sys
import tempfile
import time
import wave
from dataclasses import replace
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from meetrec.audio import AUDIO_FILE, MIC_PCM, RATE, SYS_PCM  # noqa: E402
from meetrec.config import SECRET_ANTHROPIC, Settings, get_secret  # noqa: E402
from meetrec.pipeline.job import process_meeting  # noqa: E402
from meetrec.store.db import Store  # noqa: E402

LINES = [  # (piste, voix n°, texte)
    ("mic", 0, "Bonjour à tous, merci d'être là. Nous devons valider le budget du projet avant la fin du mois."),
    ("sys", 1, "Bonjour. De mon côté le devis du fournisseur est prêt, il s'élève à douze mille euros."),
    ("mic", 0, "Très bien. Je propose que l'on signe le devis vendredi et que la livraison commence en janvier."),
    ("sys", 1, "D'accord, je prépare le contrat et je vous l'envoie demain matin."),
]

PS = r"""
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
$voices = @($s.GetInstalledVoices() | Where-Object { $_.Enabled } | ForEach-Object { $_.VoiceInfo })
$fr = @($voices | Where-Object { $_.Culture.Name -like 'fr*' })
if ($fr.Count -gt 0) { $voices = $fr }
$v = $voices[[int]$args[1] % $voices.Count]
$s.SelectVoice($v.Name)
$fmt = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000, 'Sixteen', 'Mono')
$s.SetOutputToWaveFile($args[0], $fmt)
$s.Speak($args[2])
$s.Dispose()
Write-Output "$($v.Name) [$($v.Culture.Name)]"
"""


def synth(text: str, voice: int, path: Path) -> tuple[np.ndarray, str]:
    script = path.with_suffix(".ps1")
    script.write_text(PS, encoding="utf-8-sig")
    out = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), str(path), str(voice), text],
        capture_output=True, text=True, check=True,
    )
    with wave.open(str(path), "rb") as w:
        assert w.getframerate() == RATE and w.getnchannels() == 1
        return np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float32), out.stdout.strip()


def main() -> None:
    engine = sys.argv[1] if len(sys.argv) > 1 else "local"
    work = Path(tempfile.mkdtemp(prefix="meetrec_e2e_"))
    folder = work / "reunion"
    folder.mkdir()
    tracks = {"mic": [], "sys": []}
    pos = RATE  # 1 s de silence au début
    voices = set()
    for i, (track, voice, text) in enumerate(LINES):
        audio, name = synth(text, voice, work / f"line{i}.wav")
        voices.add(name)
        tracks[track].append((pos, audio))
        if track == "sys":  # écho : le micro capte les haut-parleurs, atténué et légèrement retardé
            tracks["mic"].append((pos + int(0.08 * RATE), audio * 0.25))
        pos += len(audio) + RATE
    print("Voix utilisées :", ", ".join(sorted(voices)))
    total = pos
    for track, name in (("mic", MIC_PCM), ("sys", SYS_PCM)):
        buf = np.zeros(total + RATE, dtype=np.float32)
        for start, audio in tracks[track]:
            buf[start : start + len(audio)] += audio
        (folder / name).write_bytes(np.clip(buf, -32767, 32767).astype("<i2").tobytes())

    settings = replace(Settings.load(), stt_engine=engine, export_md=True, export_docx=True)
    if settings.llm_engine == "claude" and not get_secret(SECRET_ANTHROPIC):
        settings.llm_engine = "none"
        print("Pas de clé Anthropic configurée : compte rendu IA non testé.")
    store = Store(work / "meetrec.db")
    mid = store.create_meeting("Réunion de test synthétique", "2026-11-13T10:00:00", str(folder))
    store.update_meeting(mid, duration=total / RATE, status="recorded")
    store.add_marker(mid, 12.0, "Montant du devis")

    t0 = time.time()
    last = [""]

    def report(msg: str) -> None:
        head = msg.split(":")[0]
        if head != last[0]:
            last[0] = head
            print(f"  [{time.time() - t0:6.1f} s] {msg}")

    from meetrec.store.voices import VoiceStore

    # Empreintes vocales du test rangées à part : rien n'est écrit dans les voix réelles
    warning = process_meeting(mid, settings, store, report, voices_store=VoiceStore(work / "voices.db"))
    m = store.get_meeting(mid)
    print(f"\nStatut : {m['status']} ; moteur : {m['engine']} ; durée audio {total / RATE:.0f} s ; traitement {time.time() - t0:.0f} s")
    if warning:
        print("Avertissement :", warning)
    print("Locuteurs :", store.speakers(mid))
    print("Fichiers :", sorted(p.name for p in folder.iterdir()))
    print("\n" + (folder / "compte-rendu.md").read_text(encoding="utf-8"))
    assert (folder / AUDIO_FILE).exists() and (folder / "compte-rendu.docx").exists()


if __name__ == "__main__":
    main()
