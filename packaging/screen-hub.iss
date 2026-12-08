; SPDX-License-Identifier: GPL-3.0-or-later
;
; Inno Setup script for the Windows installer. Build the app first (see screen-hub.spec), then:
;   ISCC /DAppVersion=0.1.0 packaging\screen-hub.iss
; Result: dist\screen-hub-<version>-windows-setup.exe
; Installs per user (no administrator rights needed). Settings live in %APPDATA%\Screen Hub and are kept
; on uninstall.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

[Setup]
AppId={{8FD3ACD7-D1C6-4646-950D-9D74B4FFCB27}
AppName=Screen Hub
AppVersion={#AppVersion}
AppPublisher=MuriloTeshima
AppPublisherURL=https://github.com/MuriloTeshima/screen-hub
AppSupportURL=https://github.com/MuriloTeshima/screen-hub/issues
DefaultDirName={autopf}\Screen Hub
DefaultGroupName=Screen Hub
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
LicenseFile=..\LICENSE
SetupIconFile=..\res\icons\app\icon.ico
UninstallDisplayIcon={app}\screen-hub.exe
OutputDir=..\dist
OutputBaseFilename=screen-hub-{#AppVersion}-windows-setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked
Name: "startup"; Description: "Start Screen Hub when I sign in (hidden in the tray)"; GroupDescription: "Startup:"; Flags: unchecked

[Files]
Source: "..\dist\screen-hub\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\Screen Hub"; Filename: "{app}\screen-hub.exe"
Name: "{autodesktop}\Screen Hub"; Filename: "{app}\screen-hub.exe"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "Screen Hub"; ValueData: """{app}\screen-hub.exe"" --tray"; Flags: uninsdeletevalue; Tasks: startup

[Run]
Filename: "{app}\screen-hub.exe"; Description: "{cm:LaunchProgram,Screen Hub}"; Flags: nowait postinstall skipifsilent
