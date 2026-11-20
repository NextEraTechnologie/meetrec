# MeetRec

Widget flottant Windows qui enregistre le micro et le son du PC pendant une réunion (visio ou présentiel),
puis produit une transcription avec locuteurs, un compte rendu en français et des exports Markdown / Word.
Le widget et toutes les fenêtres de l'application sont exclus des partages et captures d'écran.

> Prévenez toujours les participants avant d'enregistrer : c'est une obligation légale.

## Lancer

Double-cliquez sur `MeetRec.bat`, ou :

```bash
uv run python -m meetrec
```

Première installation : `uv sync --extra gpu` (l'extra `gpu` ajoute les bibliothèques CUDA pour Whisper sur carte NVIDIA).

## Utilisation

| Action | Bouton | Raccourci par défaut |
|---|---|---|
| Démarrer / arrêter | ● / ■ | Ctrl+Alt+R |
| Pause / reprise | ❚❚ / ▶ | Ctrl+Alt+P |
| Marqueur (le bouton ouvre aussi une note) | ⚑ | Ctrl+Alt+M |
| Masquer / afficher le widget | – | Ctrl+Alt+H |
| Historique, réglages | ☰, ⚙ | |

À l'arrêt, le traitement démarre seul : compression audio, transcription, séparation des locuteurs,
traduction du darija, compte rendu, exports. Chaque réunion a son dossier dans `Documents\Reunions`
(`audio.opus`, `compte-rendu.md`, `compte-rendu.docx`). Dans l'historique : recherche, renommage des
locuteurs, écoute (clic sur un horodatage), ré-export, nouvelle transcription avec un autre moteur.

## Réglages

- **Transcription locale** : Whisper `large-v3-turbo` sur le GPU (repli automatique sur le processeur).
  Le modèle (~1,6 Go) est téléchargé au premier usage.
- **Langues** : l'audio est découpé aux silences, puis chaque passage en tranches d'environ 2,5 s coupées
  aux creux de la voix. Chaque tranche est rattachée à la plus vraisemblable des langues listées
  (`fr,en,ar` par défaut ; `ar` = darija), et les tranches voisines de même langue sont transcrites d'un
  seul tenant. Une phrase peut donc changer de langue sans pause. Whisper ne traduit jamais : le français
  reste en français, l'anglais en anglais.
- **Voix** : chaque piste est découpée en tours de parole regroupés finement, puis les groupes dont les
  empreintes vocales se ressemblent sont fusionnés (une personne qui change de langue reste un seul
  locuteur). Quand vous donnez son nom à un locuteur dans l'historique (onglet « Locuteurs »), sa voix est
  mémorisée et il sera nommé tout seul dans les réunions suivantes. Le compte rendu indique le temps de
  parole de chacun. Les empreintes sont des données biométriques : elles restent dans
  `%APPDATA%\MeetRec\voices.db` (jamais dans le dossier des réunions) et se suppriment depuis
  « Voix mémorisées… ». Seuils dans `settings.json` : `voice_merge_threshold` (0,32),
  `voice_match_threshold` (0,35).
- **Mémoire du GPU** : un seul modèle Whisper est chargé à la fois. S'il reste moins de 1,3 Go de mémoire
  GPU libre, la transcription passe sur le processeur (beaucoup plus lent) et un avertissement s'affiche.
  Ne lancez pas deux traitements en même temps.
- **ChatGPT via Hermes** : moteur de traduction et de compte rendu qui passe par Hermes Agent
  (`hermes -z`), donc par l'abonnement ChatGPT déjà connecté dans Hermes. MeetRec ne lit aucun jeton.
  Chaque appel lance Hermes sans mémoire, sans règles personnelles et sans outil sensible.
- **Darija** : les passages en darija sont retranscrits par un modèle Whisper spécialisé, s'il est présent dans
  `%APPDATA%\MeetRec\models\whisper-medium-darija-combined-ct2`, puis traduits en français — par le LLM
  configuré, sinon par un traducteur local (NLLB, `…\models\nllb-200-distilled-600M-ct2`, licence non
  commerciale). Une case des réglages fait aussi traduire l'anglais. Pour recréer ces deux modèles :

  ```bash
  uv run --no-project --python 3.12 --with "transformers>=4.40,<5" --with torch --with ctranslate2 ct2-transformers-converter --model amineouaki/whisper-medium-darija-combined --output_dir "%APPDATA%\MeetRec\models\whisper-medium-darija-combined-ct2" --quantization float16
  ```

  ```bash
  uv run --no-project --python 3.12 --with "transformers>=4.40,<5" --with torch --with ctranslate2 --with sentencepiece ct2-transformers-converter --model facebook/nllb-200-distilled-600M --output_dir "%APPDATA%\MeetRec\models\nllb-200-distilled-600M-ct2" --quantization int8 --copy_files tokenizer.json
  ```
- **Transcription cloud** : toute API compatible OpenAI `/audio/transcriptions` (URL, modèle, clé) —
  par exemple OpenAI (`https://api.openai.com/v1`, `whisper-1`) ou Groq
  (`https://api.groq.com/openai/v1`, `whisper-large-v3`).
- **Compte rendu** : Claude (clé API Anthropic) ou Ollama en local. Sans clé, la transcription est quand
  même produite ; « Refaire le compte rendu » dans l'historique le génère plus tard.
- Les clés sont stockées dans le Gestionnaire d'identifiants Windows, les réglages dans `%APPDATA%\MeetRec`.

## Limites connues

- L'exclusion de capture masque la fenêtre dans Teams, Zoom, Meet, OBS, l'outil Capture ; elle ne protège pas
  d'une photo de l'écran.
- Le darija reste le maillon le plus fragile : un mot mal entendu donne une traduction fausse, surtout avec
  le traducteur local. Une clé Claude améliore nettement la traduction (elle s'appuie sur le contexte).
- Un changement de langue est repéré à la tranche près (1,5 à 3,5 s) : un mot isolé d'une autre langue
  au milieu d'une phrase reste transcrit dans la langue de sa tranche. Dans une tranche en darija, il sort
  en phonétique arabe et c'est la traduction qui le rétablit.
- Sans casque, le micro capte les haut-parleurs ; les doublons sont retirés à la fusion, mais un casque
  donne une meilleure séparation « moi / les autres ».

## Développement

```bash
uv run pytest
```

- `tools/smoke_record.py` : enregistre quelques secondes et vérifie les deux pistes.
- `tools/smoke_ui.py` : vérifie widget, exclusion de capture, raccourcis, cycle d'enregistrement.
- `tools/probe_voices.py`, `tools/probe_recognition.py` : mesure des empreintes vocales et test de la
  reconnaissance sur de vraies voix. `tools/smoke_voices_ui.py` : interface des voix.
- `tools/inspect_meetings.py` : réglages actifs et transcriptions enregistrées. `tools/reprocess.py <id>` :
  retraite une réunion de l'historique (à ne pas lancer pendant qu'un traitement tourne dans l'application).
- `tools/probe_languages.py`, `tools/probe_mixed.py`, `tools/transcribe_folder.py` : diagnostics du choix de
  langue par passage et des phrases mêlant plusieurs langues.
- `tools/e2e_synthetic.py` : pipeline complet sur une réunion fabriquée par synthèse vocale.

## Installation, versions et sauvegardes

- **Installateur :** `powershell -File tools/build_installer.ps1` produit `build/installer/MeetRec-Setup-<version>.exe`
  (PyInstaller + Inno Setup, sans droits administrateur, biblioth�ques CUDA incluses). Il n'efface jamais les
  r�unions, la base ni les voix m�moris�es.
- **Versions :** `python -m tools.release patch|minor|major` lance les tests, num�rote (`meetrec/__init__.py`,
  `pyproject.toml`), commite, pose l'�tiquette `vX.Y.Z`, pousse, construit l'installateur et cr�e la release GitHub.
- **Sauvegarde du code :** `powershell -File tools/install_auto_backup.ps1` pousse chaque commit tout seul et, chaque
  jour � 18 h, l'�tat du dossier sur la branche `sauvegarde-auto` (sans toucher � `main`).
- **Sauvegarde des donn�es :** R�glages ? � Sauvegarder l'historique, la base et les voix� � cr�e un zip (base, voix,
  r�glages, un Markdown par r�union, audio en option). Restauration, MeetRec ferm� :
  `python -m tools.restore_backup sauvegarde.zip`.
- **Calendrier :** R�glages ? Contexte de la r�union. Le lien iCal secret (Google Agenda, Outlook) donne titre et
  participants ; ils guident la correction des noms et le compte rendu. La fen�tre de visio ouverte donne un titre � d�faut.

## Serveur, web et t�l�phone

Voir [docs/serveur.md](docs/serveur.md) : serveur Docker, application web installable, GPU � la demande, fournisseurs de LLM, widget en mode serveur.
