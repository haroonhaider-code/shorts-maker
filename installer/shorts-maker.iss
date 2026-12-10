; Shorts Maker - Inno Setup installer script
; Builds ShortsMaker-Setup.exe from the PyInstaller bundle.
;
; How it is built (GitHub Actions, Windows runner):
;   1. pyinstaller builds dist\ShortsMaker\ShortsMaker.exe
;   2. ISCC compiles this script:  ISCC.exe installer\shorts-maker.iss
;   3. Output: installer-output\ShortsMaker-Setup.exe
;
; How to build it by hand on Windows (Inno Setup 6 installed):
;   "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" installer\shorts-maker.iss
; Run from the repo root, so the relative paths below resolve.
;
; Notes:
; - All Source paths are relative to this script's folder (installer\).
;   ..\dist\ShortsMaker is the PyInstaller onedir output at repo root.
; - The app binds only 127.0.0.1:8000 and writes under its own
;   _internal\storage folder, so a per-user install is enough:
;   PrivilegesRequired=lowest, no admin rights needed.
; - The bundle is 64-bit (Python 3.11), so MinVersion 6.3 (Windows 8.1+).
; - FFmpeg is NOT bundled (same as the bare .exe): it must be installed
;   on Windows and on PATH for video cut/export to work.
; - The setup exe itself is never committed to the repo (hundreds of MB).
;   It is uploaded as a GitHub Actions artifact instead.

#define MyAppName "Shorts Maker"
#define MyAppVersion "1.0.0"
#define MyAppPublisher "Haroon Haider"
#define MyAppExeName "ShortsMaker.exe"

[Setup]
AppId={{276F30D7-E139-4590-89BB-AB32224A0222}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
VersionInfoVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL=https://github.com/haroonhaider-code/shorts-maker
AppSupportURL=https://github.com/haroonhaider-code/shorts-maker
AppUpdatesURL=https://github.com/haroonhaider-code/shorts-maker
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
MinVersion=6.3
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64
OutputDir=..\installer-output
OutputBaseFilename=ShortsMaker-Setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
UninstallDisplayName={#MyAppName}

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "..\dist\ShortsMaker\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{group}\{cm:UninstallProgram,{#MyAppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#MyAppName}}"; Flags: nowait postinstall skipifsilent
