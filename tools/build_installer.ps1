# Construit l'installateur : build\installer\MeetRec-Setup-<version>.exe
# Prérequis : environnement .venv (uv sync) et Inno Setup 6 (winget install JRSoftware.InnoSetup).
param([switch]$SkipPyInstaller)
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot)

$version = (Select-String -Path "meetrec\__init__.py" -Pattern '__version__ = "([^"]+)"').Matches[0].Groups[1].Value
Write-Host "MeetRec $version"

$iscc = @("$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe", "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
          "$env:ProgramFiles\Inno Setup 6\ISCC.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) { throw "Inno Setup 6 introuvable : winget install JRSoftware.InnoSetup" }

if (-not $SkipPyInstaller) {
    & .venv\Scripts\python.exe installer\make_icon.py
    & .venv\Scripts\python.exe -m PyInstaller installer\meetrec.spec --noconfirm --distpath build\dist --workpath build\work
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller a échoué" }
}
& $iscc "/DAppVersion=$version" installer\meetrec.iss
if ($LASTEXITCODE -ne 0) { throw "Inno Setup a échoué" }
Get-Item "build\installer\MeetRec-Setup-$version.exe" | Select-Object FullName, @{n="Mo";e={[math]::Round($_.Length/1MB)}}
