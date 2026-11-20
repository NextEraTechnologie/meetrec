# MeetRec sur un serveur : navigateur, téléphone et GPU à la demande

## Architecture

```
 Widget Windows ──┐                       ┌─► Worker GPU (à la demande) ─ Whisper + darija + voix
 Navigateur / PWA ─┼─► HTTPS ─► Serveur ──┤
 Téléphone (PWA) ──┘   (VPS léger,        └─► Fournisseur de LLM (OpenAI, OpenRouter, Anthropic,
                        toujours allumé)        Ollama/vLLM sur le même serveur, ChatGPT via Hermes)
```

- **Le son du PC (visioconférence) ne peut être capté que par le widget Windows.** Un navigateur ou un
  téléphone n'enregistre que son micro. Le widget capte, le serveur traite.
- **Serveur** (`meetrec.server`) : API, application web installable (PWA), file de traitement, comptes rendus,
  historique, voix mémorisées, exports, e-mail. Pas besoin de GPU.
- **Worker GPU** (`meetrec.server --worker`) : la transcription et la séparation des voix. Il peut tourner sur la
  même machine ou sur un GPU loué à la minute, démarré quand une réunion arrive et éteint ensuite. Il ne garde
  aucun audio : le fichier est effacé à la fin de chaque tâche.

## 1. Installer le serveur (VPS)

Un VPS de 2 vCPU / 4 Go suffit sans GPU local. Un nom de domaine pointé sur lui est nécessaire : le micro d'un
navigateur et l'installation sur téléphone exigent HTTPS.

```bash
git clone https://github.com/NextEraTechnologie/meetrec.git && cd meetrec
printf "DOMAIN=meetrec.mondomaine.fr\nMEETREC_TOKEN=%s\n" "$(openssl rand -base64 32 | tr -d '=+/')" > .env
docker compose up -d
```

Ouvrez `https://meetrec.mondomaine.fr`, entrez le jeton (celui du fichier `.env`), puis ⚙ Réglages.
Sur téléphone : menu du navigateur → « Ajouter à l'écran d'accueil ».

## 2. Choisir le modèle de langage (compte rendu, traduction, correction, lecture des captures)

Réglages → Compte rendu. Un seul formulaire couvre :

| Fournisseur | Moteur | Adresse | Modèle |
|---|---|---|---|
| OpenAI (clé API) | compatible OpenAI | `https://api.openai.com/v1` | celui de votre choix |
| OpenRouter, Together, Groq, Mistral… | compatible OpenAI | leur adresse `/v1` | leur identifiant |
| Modèle auto-hébergé (vLLM, LM Studio…) | compatible OpenAI | `http://ollama:11434/v1` ou votre serveur | votre modèle |
| Ollama sur le même serveur | `docker compose --profile llm up -d`, moteur Ollama | `http://ollama:11434` | ex. `qwen2.5:14b` |
| Claude | Claude | — | `claude-opus-5-5`… |
| ChatGPT sans clé API | Hermes | installé et connecté sur ce serveur | — |

- « Modèle rapide » : un modèle moins cher et plus rapide, utilisé seulement pour la traduction et la correction.
- « Taille maximale d'une demande » : à baisser pour un petit modèle local (contexte court). MeetRec compacte alors
  la transcription par étapes, quelle que soit la durée de la réunion.
- **Abonnement ChatGPT et clé API sont deux produits distincts.** Hermes utilise l'abonnement, mais seulement là où
  il est connecté ; sur le serveur, il faut s'y connecter une fois. Sans cela, utilisez une clé API (facturation à l'usage).
- Les clés sont stockées sur le serveur (fichier `secrets.json` en lecture seule), jamais renvoyées à l'interface.
- Lire les captures d'écran exige un modèle qui accepte les images.

## 3. Transcription sur GPU

**Même machine** : `docker compose --profile gpu up -d`, puis Réglages → Worker GPU : adresse `http://worker:8100`,
jeton = `MEETREC_WORKER_TOKEN` de `.env`.

**GPU à la demande (recommandé pour un usage sporadique)** : louez un GPU à la minute (RunPod, Vast, Modal…) et
lancez-y l'image `deploy/Dockerfile.worker` avec `MEETREC_WORKER_TOKEN`. Renseignez :

- *Adresse du worker* : l'URL publique du GPU (sur RunPod : `https://<id-du-pod>-8100.proxy.runpod.net`) ;
- *Adresse de démarrage* / *d'arrêt* : deux adresses appelées en POST pour allumer et éteindre la machine
  (RunPod : `https://rest.runpod.io/v1/pods/<id>/start` et `/stop`, avec l'en-tête `Bearer <clé RunPod>` dans
  « En-tête Authorization ») ;
- *Arrêt après* : minutes d'inactivité avant extinction (5 par défaut).

À l'arrivée d'une réunion, le serveur démarre le GPU (jusqu'à 7 minutes d'attente), envoie l'audio, suit la
progression puis l'éteint après le délai. **Les adresses RunPod ci-dessus sont données de mémoire : vérifiez-les dans
leur documentation, je n'ai pas pu les tester sans compte.** Pour un autre fournisseur, n'importe quelles adresses
POST font l'affaire (un petit script suffit).

Mesurer avant de choisir : sur la machine GPU, `python -m tools.bench_pipeline <dossier avec audio.opus>` donne le
temps de chaque étape et le rapport durée/calcul.

Les modèles (Whisper, voix) se téléchargent au premier traitement dans le volume `/data` : prévoyez un volume
persistant, sinon chaque démarrage à froid les retélécharge. Le modèle darija se dépose dans
`/data/config/models/whisper-medium-darija-combined-ct2`.

## 4. Widget Windows en mode serveur

Réglages → Serveur MeetRec : adresse (`https://meetrec.mondomaine.fr`) et jeton, « Tester la connexion ».
Dès lors, à l'arrêt d'un enregistrement le widget compresse l'audio, l'envoie, suit l'avancement (barre de
progression), recopie le résultat dans son historique local, puis exporte et envoie l'e-mail comme avant.
L'enregistrement reste sur le PC. Vider l'adresse du serveur revient au traitement local.

## Sécurité

- Le jeton donne un accès complet : longueur ≥ 32 caractères, jamais dans une URL partagée. L'URL `?token=` n'est
  utilisée que pour le lecteur audio de la page.
- Les réunions sont stockées en clair sur le disque du VPS : chiffrez le disque si besoin.
- Les captures d'écran et l'audio ne sortent du serveur que vers le fournisseur de LLM choisi (texte et images) et le
  worker GPU (audio, effacé après usage).
