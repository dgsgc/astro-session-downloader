; Astro Session Downloader for Windows: the installer (Inno Setup 6). Built by windows/build.ps1, which
; passes /DAppVersion=... /DStage=<folder with python\, app\, icon.ico, VERSION, BUILD>.
;
; Installs for the current user only (no admin rights), into %LOCALAPPDATA%\Programs. The tray icon
; runs the downloader and starts at login; uninstalling stops it and removes the login entry, and
; keeps the settings and logs in %APPDATA%\Astro Session Downloader. Downloaded frames are never touched.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef Stage
  #define Stage "build\stage"
#endif

[Setup]
AppId={{33575130-87E2-4820-91B0-28FD7B12057E}
AppName=Astro Session Downloader
AppVersion={#AppVersion}
AppVerName=Astro Session Downloader {#AppVersion}
AppPublisher=Astro imaging tools
AppPublisherURL=https://astroimagingtools.com/
AppSupportURL=https://astroimagingtools.com/astro-session-downloader/
AppUpdatesURL=https://astroimagingtools.com/astro-session-downloader/
DefaultDirName={localappdata}\Programs\Astro Session Downloader
DisableDirPage=yes
DisableProgramGroupPage=yes
DisableReadyPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputBaseFilename=Astro-Session-Downloader-Setup
SetupIconFile={#Stage}\icon.ico
UninstallDisplayIcon={app}\icon.ico
UninstallDisplayName=Astro Session Downloader
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=no
RestartApplications=no

[Files]
Source: "{#Stage}\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion createallsubdirs

[Icons]
Name: "{autoprograms}\Astro Session Downloader"; Filename: "{app}\python\pythonw.exe"; Parameters: "-s -B -m asdwin.tray"; WorkingDir: "{app}"; IconFilename: "{app}\icon.ico"; Comment: "Copies last night's frames off your ASIAIRs"

[Registry]
; Start at login (the tray's "Start at Login" turns this off and on).
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "Astro Session Downloader"; ValueData: """{app}\python\pythonw.exe"" -s -B -m asdwin.tray"; Flags: uninsdeletevalue
; The app's name for alerts and the link they open: written by the tray (asdwin/alert.py), removed here.
Root: HKCU; Subkey: "Software\Classes\AppUserModelId\dgsgc.AstroSessionDownloader"; Flags: dontcreatekey uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\astro-session-downloader"; Flags: dontcreatekey uninsdeletekey

[Run]
Filename: "{app}\python\pythonw.exe"; Parameters: "-s -B -m asdwin.tray"; WorkingDir: "{app}"; Description: "Start Astro Session Downloader"; Flags: postinstall nowait skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}"

[Code]
// Stop this app's Python processes, so their files can be replaced (update) or deleted
// (uninstall). Only processes running from this app's folder are stopped.
procedure StopApp();
var
  R: Integer;
  Dir: String;
begin
  Dir := ExpandConstant('{app}');
  Exec(ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'),
    '-NoProfile -NonInteractive -Command "Get-Process python,pythonw -ErrorAction SilentlyContinue | ' +
    'Where-Object { $_.Path -and $_.Path.StartsWith(''' + Dir + '\'', [StringComparison]::OrdinalIgnoreCase) } | Stop-Process -Force"',
    '', SW_HIDE, ewWaitUntilTerminated, R);
  Sleep(500);
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  if DirExists(ExpandConstant('{app}')) then
    StopApp();
  Result := '';
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usUninstall then
    StopApp();
end;
