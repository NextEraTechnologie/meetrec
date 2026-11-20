"""Publie une version numérotée : tests, numéro de version, commit, étiquette vX.Y.Z, push, installateur, release GitHub.

    python -m tools.release patch            # 0.2.0 -> 0.2.1   (ou minor, major, ou un numéro : 1.0.0)
    python -m tools.release minor --no-build # sans (re)construire l'installateur
    python -m tools.release patch --notes "Texte des notes de version"

Tout ce qui est modifié dans le dossier est inclus dans le commit de version.
"""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def tool(name: str, *fallbacks: str) -> str:
    found = shutil.which(name)
    if found:
        return found
    for path in fallbacks:
        if Path(path).is_file():
            return path
    sys.exit(f"{name} introuvable.")


GIT = tool("git", r"C:\Program Files\Git\cmd\git.exe")
GH = tool("gh", r"C:\Program Files\GitHub CLI\gh.exe")


def run(*command: str, capture: bool = False) -> str:
    result = subprocess.run(command, cwd=ROOT, text=True, encoding="utf-8", capture_output=capture)
    if result.returncode != 0:
        sys.exit(f"Échec : {' '.join(command)}\n{result.stderr if capture else ''}")
    return result.stdout.strip() if capture else ""


def current_version() -> str:
    return re.search(r'__version__ = "([^"]+)"', (ROOT / "meetrec" / "__init__.py").read_text(encoding="utf-8")).group(1)


def next_version(current: str, bump: str) -> str:
    if re.fullmatch(r"\d+\.\d+\.\d+", bump):
        return bump
    major, minor, patch = (int(x) for x in current.split("."))
    return {"major": f"{major + 1}.0.0", "minor": f"{major}.{minor + 1}.0", "patch": f"{major}.{minor}.{patch + 1}"}[bump]


def write_version(version: str) -> None:
    init = ROOT / "meetrec" / "__init__.py"
    init.write_text(re.sub(r'__version__ = "[^"]+"', f'__version__ = "{version}"', init.read_text(encoding="utf-8")),
                    encoding="utf-8")
    pyproject = ROOT / "pyproject.toml"
    pyproject.write_text(re.sub(r'(?m)^version = "[^"]+"', f'version = "{version}"', pyproject.read_text(encoding="utf-8"), count=1),
                         encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("bump", help="patch, minor, major ou un numéro X.Y.Z")
    parser.add_argument("--no-build", action="store_true", help="ne pas construire l'installateur")
    parser.add_argument("--notes", default="", help="notes de version (sinon : liste des commits depuis la précédente)")
    args = parser.parse_args()

    version = next_version(current_version(), args.bump)
    tag = f"v{version}"
    if run(GIT, "tag", "--list", tag, capture=True):
        sys.exit(f"La version {tag} existe déjà.")

    print("Tests…")
    run(sys.executable, "-m", "pytest", "-q")
    write_version(version)
    previous = run(GIT, "describe", "--tags", "--abbrev=0", capture=True) if run(GIT, "tag", capture=True) else ""
    notes = args.notes or run(GIT, "log", "--pretty=- %s", f"{previous}..HEAD" if previous else "HEAD", capture=True)

    run(GIT, "add", "-A")
    if run(GIT, "status", "--porcelain", capture=True):  # rien à commiter si le numéro est déjà à jour
        run(GIT, "commit", "-m", f"Version {version}", "-m", "Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>")
    run(GIT, "tag", "-a", tag, "-m", f"MeetRec {version}")
    # Le hook post-commit pousse déjà HEAD en arrière-plan : on le laisse finir, puis on vérifie plutôt que de se
    # battre pour le verrou de la branche distante
    time.sleep(6)
    subprocess.run((GIT, "push", "origin", "HEAD"), cwd=ROOT, capture_output=True)
    head = run(GIT, "rev-parse", "HEAD", capture=True)
    remote = run(GIT, "ls-remote", "origin", "refs/heads/main", capture=True).split("\t")[0]
    if head != remote:
        sys.exit("La branche main distante n'est pas à jour : relancez la publication.")
    run(GIT, "push", "origin", tag)

    assets = []
    if not args.no_build:
        print("Construction de l'installateur (plusieurs minutes)…")
        run("powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ROOT / "tools" / "build_installer.ps1"))
        assets.append(str(ROOT / "build" / "installer" / f"MeetRec-Setup-{version}.exe"))
    # L'intégration continue macOS (déclenchée par l'étiquette) peut avoir créé la release avant nous pour y joindre le .dmg
    exists = subprocess.run((GH, "release", "view", tag), cwd=ROOT, capture_output=True).returncode == 0
    if exists:
        run(GH, "release", "edit", tag, "--title", f"MeetRec {version}", "--notes", notes or f"MeetRec {version}")
        if assets:
            run(GH, "release", "upload", tag, *assets, "--clobber")
    else:
        run(GH, "release", "create", tag, "--title", f"MeetRec {version}", "--notes", notes or f"MeetRec {version}", *assets)
    print(f"Version {version} publiée : {run(GH, 'release', 'view', tag, '--json', 'url', '-q', '.url', capture=True)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
