# Sauvegarde automatique du dossier de travail sur GitHub, sans toucher à la branche en cours :
# l'état exact des fichiers (y compris ceux pas encore commités) est enregistré sur la branche « sauvegarde-auto ».
# Planifiée chaque jour par tools/install_auto_backup.ps1 ; sans changement depuis la dernière fois, ne fait rien.
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot)
$git = (Get-Command git -ErrorAction SilentlyContinue).Source
if (-not $git) { $git = "C:\Program Files\Git\cmd\git.exe" }
$env:GIT_INDEX_FILE = Join-Path $env:TEMP "meetrec-sauvegarde-index"
Remove-Item $env:GIT_INDEX_FILE -ErrorAction SilentlyContinue
try {
    & $git read-tree HEAD
    & $git add -A
    $tree = (& $git write-tree).Trim()
    $parent = (& $git rev-parse --verify -q refs/heads/sauvegarde-auto 2>$null)
    $baseTree = if ($parent) { (& $git rev-parse "$parent^{tree}").Trim() } else { (& $git rev-parse "HEAD^{tree}").Trim() }
    if ($tree -eq $baseTree) { Write-Host "Rien de nouveau à sauvegarder."; exit 0 }
    if (-not $parent) { $parent = (& $git rev-parse HEAD).Trim() }
    $message = "Sauvegarde automatique du {0:dd/MM/yyyy HH:mm}" -f (Get-Date)
    $commit = (& $git commit-tree $tree -p $parent -m $message).Trim()
    & $git update-ref refs/heads/sauvegarde-auto $commit
    & $git push --quiet --force origin sauvegarde-auto
    Write-Host "Sauvegarde poussée : $commit"
} finally {
    Remove-Item $env:GIT_INDEX_FILE -ErrorAction SilentlyContinue
}
