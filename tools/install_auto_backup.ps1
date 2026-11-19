# Active la sauvegarde automatique sur GitHub :
#  - chaque commit est poussé tout seul (hook tools/hooks/post-commit) ;
#  - chaque jour à 18 h, l'état du dossier (même non commité) est poussé sur la branche « sauvegarde-auto ».
# Pour désactiver : Unregister-ScheduledTask MeetRec-sauvegarde -Confirm:$false ; git config --unset core.hooksPath
$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot
$git = (Get-Command git -ErrorAction SilentlyContinue).Source
if (-not $git) { $git = "C:\Program Files\Git\cmd\git.exe" }
& $git -C $root config core.hooksPath tools/hooks

$action = New-ScheduledTaskAction -Execute "powershell.exe" -WorkingDirectory $root `
    -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$root\tools\auto_backup.ps1`""
$trigger = New-ScheduledTaskTrigger -Daily -At 18:00
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName "MeetRec-sauvegarde" -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
Write-Host "Sauvegarde automatique activée (tâche MeetRec-sauvegarde, tous les jours à 18 h)."
