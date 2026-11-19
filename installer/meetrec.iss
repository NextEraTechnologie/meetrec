; Installateur MeetRec (Inno Setup) : un seul MeetRec-Setup-<version>.exe, sans droits administrateur.
; Compilation : tools/build_installer.ps1  (passe /DAppVersion=x.y.z)
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

[Setup]
AppId={{6E0F5B7A-3C41-4F0B-9B6D-4D8C2E7A91B2}
AppName=MeetRec
AppVersion={#AppVersion}
AppPublisher=MeetRec
DefaultDirName={autopf}\MeetRec
DefaultGroupName=MeetRec
PrivilegesRequired=lowest
OutputDir=..\build\installer
OutputBaseFilename=MeetRec-Setup-{#AppVersion}
Compression=lzma2/fast
SolidCompression=yes
ArchitecturesInstallIn64BitMode=x64compatible
ArchitecturesAllowed=x64compatible
WizardStyle=modern
UninstallDisplayIcon={app}\MeetRec.exe
CloseApplications=force
RestartApplications=no
#ifexist "meetrec.ico"
SetupIconFile=meetrec.ico
#endif

[Languages]
Name: "french"; MessagesFile: "compiler:Languages\French.isl"

[Tasks]
Name: "desktopicon"; Description: "Créer un raccourci sur le Bureau"; Flags: unchecked
Name: "startup"; Description: "Lancer MeetRec au démarrage de Windows"; Flags: unchecked

[Files]
Source: "..\build\dist\MeetRec\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{group}\MeetRec"; Filename: "{app}\MeetRec.exe"
Name: "{group}\Désinstaller MeetRec"; Filename: "{uninstallexe}"
Name: "{autodesktop}\MeetRec"; Filename: "{app}\MeetRec.exe"; Tasks: desktopicon
Name: "{userstartup}\MeetRec"; Filename: "{app}\MeetRec.exe"; Tasks: startup

[Run]
Filename: "{app}\MeetRec.exe"; Description: "Lancer MeetRec"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; Les réunions, la base (%APPDATA%\MeetRec) et les voix mémorisées ne sont jamais supprimées.
Type: filesandordirs; Name: "{app}"
