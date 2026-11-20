# MeetRec sur macOS

Le widget macOS fait la même chose que celui de Windows : enregistrement du micro et du son des applications,
widget flottant, marqueurs, historique, compte rendu, mode serveur. Il se construit sur un Mac (Apple Silicon,
macOS 13 ou plus) ou par l'intégration continue GitHub (`.github/workflows/macos.yml`), qui produit un `.dmg`.

## Installer

1. Ouvrez le `.dmg`, glissez **MeetRec** dans Applications.
2. Application non signée : premier lancement par **clic droit → Ouvrir** (ou
   `xattr -dr com.apple.quarantine /Applications/MeetRec.app`). Une application signée et notarisée (compte
   Apple Developer, 99 $/an) s'ouvre sans cette étape : renseignez les secrets `MACOS_CODESIGN_IDENTITY`,
   `APPLE_ID`, `APPLE_TEAM_ID`, `APPLE_APP_PASSWORD` du dépôt, la CI signe et notarise toute seule.
3. L'application n'a pas d'icône dans le Dock : le widget flottant et l'icône de la barre des menus suffisent.

## Autorisations à accorder (Réglages Système → Confidentialité et sécurité)

| Autorisation | Pourquoi | Sans elle |
|---|---|---|
| Microphone | enregistrer votre voix | pas de piste « micro » |
| Enregistrement de l'écran et du son système | capter le son de Teams, Zoom, Meet ; captures d'écran facultatives | pas de piste « son du PC » (le widget l'indique) |
| Accessibilité | raccourcis clavier globaux (Ctrl+Option+R…) | raccourcis indisponibles, le widget fonctionne |

## Ce qui diffère de Windows

- **Son du système :** macOS n'a pas de « loopback ». Un petit programme associé (`meetrec-audiotap`, Swift,
  ScreenCaptureKit) capte le son des applications. Aucun pilote virtuel (BlackHole…) à installer.
- **Invisible au partage d'écran :** MeetRec demande à macOS de cacher ses fenêtres (`NSWindow.sharingType`).
  **Depuis macOS 15, ScreenCaptureKit — utilisé par Zoom, Teams, Meet — peut ignorer ce réglage.** C'est pourquoi
  MeetRec se masque aussi entièrement dès qu'un partage d'écran est détecté (réglage activé par défaut). Ne vous
  fiez pas à l'invisibilité seule : essayez avec un collègue avant une réunion importante.
- **Transcription locale :** pas de GPU NVIDIA sur Mac, Whisper tourne sur le processeur, nettement plus lentement.
  Utilisez le **mode serveur** (Réglages → Serveur MeetRec) : l'audio part sur votre serveur GPU et le résultat revient.
- **Données :** `~/Library/Application Support/MeetRec` (réglages, base, voix) ; les secrets sont dans le Trousseau.

## Construire soi-même

```bash
uv sync --group dev --extra server
sh tools/build_macos.sh        # → build/MeetRec-<version>-macos-arm64.dmg
```

## État de la vérification

Écrit sans accès à un Mac : l'intégration continue exécute les tests (dont l'exclusion de capture d'une vraie
fenêtre et l'énumération des fenêtres), compile le programme Swift et construit le `.dmg`. **Non vérifié à la main :**
l'enregistrement réel du son système, les invites d'autorisation, le comportement sous un vrai partage Zoom/Teams.