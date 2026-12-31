; Inno Setup recipe, used by build.ps1. Installs for the current user, without administrator rights.
; The user's inventory in %LOCALAPPDATA%\RepoBridge is never touched, not even when uninstalling.

[Setup]
AppId={{6D5B9A5E-3C1F-4E0B-9B53-7C2E8F4A1D60}
AppName=RepoBridge
AppVersion={#Version}
AppVerName=RepoBridge {#Version}
AppPublisher=RepoBridge
AppPublisherURL=https://github.com/Gaawaad/RepoBridge
AppSupportURL=https://github.com/Gaawaad/RepoBridge/issues
VersionInfoVersion={#Version}
DefaultDirName={autopf}\RepoBridge
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
MinVersion=10.0.17763
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; The name is set in src\repobridge\ui\instance.py
AppMutex=RepoBridgeIsRunning
SourceDir=..
OutputDir=dist
OutputBaseFilename=RepoBridge-{#Version}-setup
SetupIconFile=packaging\repobridge.ico
UninstallDisplayIcon={app}\RepoBridge.exe
UninstallDisplayName=RepoBridge
Compression=lzma2
SolidCompression=yes
WizardStyle=modern

[Tasks]
Name: desktopicon; Description: "{cm:CreateDesktopIcon}"; Flags: unchecked

[InstallDelete]
; Parts of an earlier version that the new one may no longer have
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "dist\app\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs

[Icons]
Name: "{autoprograms}\RepoBridge"; Filename: "{app}\RepoBridge.exe"
Name: "{autodesktop}\RepoBridge"; Filename: "{app}\RepoBridge.exe"; Tasks: desktopicon

[Registry]
; RepoBridge writes this itself when the user turns on starting with Windows
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: none; ValueName: "RepoBridge"; Flags: uninsdeletevalue dontcreatekey

[Run]
Filename: "{app}\RepoBridge.exe"; Description: "{cm:LaunchProgram,RepoBridge}"; Flags: nowait postinstall skipifsilent
; An update from within RepoBridge runs silently and brings the application back
Filename: "{app}\RepoBridge.exe"; Flags: nowait; Check: WizardSilent
