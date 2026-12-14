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
; - FFmpeg is NOT bundled in the setup (same as the bare .exe), but the
;   installer now handles it automatically (see [Code] below):
;   if ffmpeg.exe is not found, it tries to install it with winget
;   (Gyan.FFmpeg). If winget is missing or the install fails, the
;   Shorts Maker install still succeeds and a plain-English message
;   tells the user how to install FFmpeg by hand.
; - Deno is handled the same way (needed for YouTube download: newer
;   yt-dlp fails without a JavaScript runtime). If deno.exe is not
;   found, the installer tries winget (DenoLand.Deno); if that fails,
;   the install still succeeds and the message tells the user how to
;   install Deno by hand. The app itself works without Deno - only
;   YouTube download needs it.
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
SetupIconFile=..\assets\shorts-maker.ico
UninstallDisplayIcon={app}\shorts-maker.ico

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "..\dist\ShortsMaker\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\assets\shorts-maker.ico"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\shorts-maker.ico"
Name: "{group}\{cm:UninstallProgram,{#MyAppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\shorts-maker.ico"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#MyAppName}}"; Flags: nowait postinstall skipifsilent

[Code]
var
  FFmpegReady: Boolean;
  FFmpegFailed: Boolean;
  DenoReady: Boolean;
  DenoFailed: Boolean;

{ --- helpers ---------------------------------------------------------- }

function FileExistsInDir(const Dir, Name: String): Boolean;
begin
  Result := FileExists(AddBackslash(Dir) + Name);
end;

{ Scan a semicolon-separated PATH value for ffmpeg.exe. }
function FFmpegOnPath(const PathValue: String): Boolean;
var
  Dir: String;
  P: Integer;
  Rest: String;
begin
  Result := False;
  Rest := PathValue;
  while Rest <> '' do
  begin
    P := Pos(';', Rest);
    if P = 0 then
    begin
      Dir := Rest;
      Rest := '';
    end
    else
    begin
      Dir := Copy(Rest, 1, P - 1);
      Rest := Copy(Rest, P + 1, Length(Rest));
    end;
    Dir := Trim(Dir);
    if (Dir <> '') and FileExistsInDir(Dir, 'ffmpeg.exe') then
    begin
      Result := True;
      Exit;
    end;
  end;
end;

function RegPathValue(const RootKey: Integer; const SubKey, ValueName: String): String;
begin
  Result := '';
  RegQueryStringValue(RootKey, SubKey, ValueName, Result);
end;

{ Check the WinGet packages folder: Gyan.FFmpeg installs the full build
  under %LOCALAPPDATA%\Microsoft\WinGet\Packages\Gyan.FFmpeg*\
  ffmpeg-<version>-full_build\bin\ffmpeg.exe }
function FFmpegInWinGetPackages(): Boolean;
var
  FindRec, FindRec2: TFindRec;
  BaseDir, PkgDir: String;
begin
  Result := False;
  BaseDir := ExpandConstant('{localappdata}\Microsoft\WinGet\Packages');
  if FindFirst(BaseDir + '\Gyan.FFmpeg*', FindRec) then
  begin
    try
      repeat
        if (FindRec.Attributes and FILE_ATTRIBUTE_DIRECTORY) <> 0 then
        begin
          PkgDir := BaseDir + '\' + FindRec.Name;
          if FileExists(PkgDir + '\bin\ffmpeg.exe') then
          begin
            Result := True;
            Exit;
          end;
          if FindFirst(PkgDir + '\ffmpeg-*-full_build', FindRec2) then
          begin
            try
              repeat
                if (FindRec2.Attributes and FILE_ATTRIBUTE_DIRECTORY) <> 0 then
                begin
                  if FileExists(PkgDir + '\' + FindRec2.Name + '\bin\ffmpeg.exe') then
                  begin
                    Result := True;
                    Exit;
                  end;
                end;
              until not FindNext(FindRec2);
            finally
              FindClose(FindRec2);
            end;
          end;
        end;
      until not FindNext(FindRec);
    finally
      FindClose(FindRec);
    end;
  end;
end;

{ Three checks, in order:
  1. where.exe ffmpeg (current session PATH)
  2. PATH re-read from the registry (winget may have updated PATH after
     this installer process started, so the session PATH is stale)
  3. WinGet packages folder (Gyan.FFmpeg install location) }
function FFmpegFound(): Boolean;
var
  ResultCode: Integer;
  PathVal: String;
begin
  if Exec(ExpandConstant('{cmd}'), '/c where.exe ffmpeg', '', SW_HIDE, ewWaitUntilTerminated, ResultCode) then
    if ResultCode = 0 then
    begin
      Result := True;
      Exit;
    end;
  PathVal := RegPathValue(HKEY_CURRENT_USER, 'Environment', 'Path') + ';' +
    RegPathValue(HKEY_LOCAL_MACHINE, 'SYSTEM\CurrentControlSet\Control\Session Manager\Environment', 'Path');
  if FFmpegOnPath(PathVal) then
  begin
    Result := True;
    Exit;
  end;
  if FFmpegInWinGetPackages() then
  begin
    Result := True;
    Exit;
  end;
  Result := False;
end;

function WingetAvailable(): Boolean;
var
  ResultCode: Integer;
begin
  Result := False;
  if Exec(ExpandConstant('{cmd}'), '/c where.exe winget', '', SW_HIDE, ewWaitUntilTerminated, ResultCode) then
    Result := ResultCode = 0;
end;

function InstallFFmpegViaWinget(): Boolean;
var
  ResultCode: Integer;
begin
  Result := False;
  if Exec(ExpandConstant('{cmd}'),
    '/c winget install --id Gyan.FFmpeg -e --accept-source-agreements --accept-package-agreements --silent --disable-interactivity',
    '', SW_HIDE, ewWaitUntilTerminated, ResultCode) then
    Result := ResultCode = 0;
end;

{ --- Deno (needed for YouTube download) ------------------------------- }

{ Scan a semicolon-separated PATH value for deno.exe. }
function DenoOnPath(const PathValue: String): Boolean;
var
  Dir: String;
  P: Integer;
  Rest: String;
begin
  Result := False;
  Rest := PathValue;
  while Rest <> '' do
  begin
    P := Pos(';', Rest);
    if P = 0 then
    begin
      Dir := Rest;
      Rest := '';
    end
    else
    begin
      Dir := Copy(Rest, 1, P - 1);
      Rest := Copy(Rest, P + 1, Length(Rest));
    end;
    Dir := Trim(Dir);
    if (Dir <> '') and FileExistsInDir(Dir, 'deno.exe') then
    begin
      Result := True;
      Exit;
    end;
  end;
end;

{ Deno's own installer puts deno.exe in %USERPROFILE%\.deno\bin.
  Also check the WinGet packages folder for a DenoLand.Deno install. }
function DenoInKnownFolders(): Boolean;
var
  FindRec: TFindRec;
  BaseDir, PkgDir: String;
begin
  Result := False;
  if FileExists(ExpandConstant('{%USERPROFILE}\.deno\bin\deno.exe')) then
  begin
    Result := True;
    Exit;
  end;
  BaseDir := ExpandConstant('{localappdata}\Microsoft\WinGet\Packages');
  if FindFirst(BaseDir + '\DenoLand.Deno*', FindRec) then
  begin
    try
      repeat
        if (FindRec.Attributes and FILE_ATTRIBUTE_DIRECTORY) <> 0 then
        begin
          PkgDir := BaseDir + '\' + FindRec.Name;
          if FileExists(PkgDir + '\deno.exe') then
          begin
            Result := True;
            Exit;
          end;
        end;
      until not FindNext(FindRec);
    finally
      FindClose(FindRec);
    end;
  end;
end;

{ Three checks, in order:
  1. where.exe deno (current session PATH)
  2. PATH re-read from the registry (winget may have updated PATH after
     this installer process started, so the session PATH is stale)
  3. Known folders (%USERPROFILE%\.deno\bin and WinGet packages) }
function DenoFound(): Boolean;
var
  ResultCode: Integer;
  PathVal: String;
begin
  if Exec(ExpandConstant('{cmd}'), '/c where.exe deno', '', SW_HIDE, ewWaitUntilTerminated, ResultCode) then
    if ResultCode = 0 then
    begin
      Result := True;
      Exit;
    end;
  PathVal := RegPathValue(HKEY_CURRENT_USER, 'Environment', 'Path') + ';' +
    RegPathValue(HKEY_LOCAL_MACHINE, 'SYSTEM\CurrentControlSet\Control\Session Manager\Environment', 'Path');
  if DenoOnPath(PathVal) then
  begin
    Result := True;
    Exit;
  end;
  if DenoInKnownFolders() then
  begin
    Result := True;
    Exit;
  end;
  Result := False;
end;

function InstallDenoViaWinget(): Boolean;
var
  ResultCode: Integer;
begin
  Result := False;
  if Exec(ExpandConstant('{cmd}'),
    '/c winget install --id DenoLand.Deno -e --accept-source-agreements --accept-package-agreements --silent --disable-interactivity',
    '', SW_HIDE, ewWaitUntilTerminated, ResultCode) then
    Result := ResultCode = 0;
end;

{ --- install hook ------------------------------------------------------ }

procedure CurStepChanged(CurStep: TSetupStep);
var
  MissingMsg: String;
begin
  if CurStep = ssPostInstall then
  begin
    { Main app files are already copied at this point, so even if the
      FFmpeg/Deno steps take a while or fail, Shorts Maker itself is installed. }
    FFmpegReady := FFmpegFound();
    if not FFmpegReady then
    begin
      WizardForm.StatusLabel.Caption := 'Installing FFmpeg (needed for video cut and export)...';
      try
        if WingetAvailable() then
        begin
          if InstallFFmpegViaWinget() then
            FFmpegReady := FFmpegFound();
        end;
      finally
        WizardForm.StatusLabel.Caption := '';
      end;
      FFmpegFailed := not FFmpegReady;
    end;
    DenoReady := DenoFound();
    if not DenoReady then
    begin
      WizardForm.StatusLabel.Caption := 'Installing Deno (needed for YouTube download)...';
      try
        if WingetAvailable() then
        begin
          if InstallDenoViaWinget() then
            DenoReady := DenoFound();
        end;
      finally
        WizardForm.StatusLabel.Caption := '';
      end;
      DenoFailed := not DenoReady;
    end;
  end;

  if (CurStep = ssDone) and (FFmpegFailed or DenoFailed) and (not WizardSilent()) then
  begin
    MissingMsg := 'Shorts Maker is installed, but some helpers could not be installed automatically.' + #13#10 + #13#10;
    if FFmpegFailed then
      MissingMsg := MissingMsg +
        'FFmpeg is needed for video cut and export. Install it yourself:' + #13#10 +
        '1. Download the "release full" zip from https://www.gyan.dev/ffmpeg/builds/' + #13#10 +
        '2. Unzip it (for example to C:\ffmpeg).' + #13#10 +
        '3. Add its bin folder (for example C:\ffmpeg\bin) to PATH, or re-run this installer after installing FFmpeg.' + #13#10 + #13#10;
    if DenoFailed then
      MissingMsg := MissingMsg +
        'Deno is needed for YouTube download. Install it yourself:' + #13#10 +
        '1. Open PowerShell and run: winget install DenoLand.Deno' + #13#10 +
        '2. Or download it from https://deno.land/' + #13#10 + #13#10;
    MissingMsg := MissingMsg + 'Shorts Maker itself is ready to open.';
    MsgBox(MissingMsg, mbInformation, MB_OK);
  end;
end;
