; ============================================================================
; CoD Weapon Lab -- Inno Setup 6 Windows Installer Script
; Produces: CodLab-v<AppVersion>-Setup.exe
;
; Build example (from repo root after `pyinstaller --clean --noconfirm codlab.spec`):
;   ISCC.exe /DAppVersion=1.0.0 /DDistDir=dist\CodLab installer\codlab.iss
;
; User workspace data lives in %LOCALAPPDATA%\CodLab\workspace and is ALWAYS
; preserved across upgrades and uninstalls.
; ============================================================================

#ifndef AppVersion
  #define AppVersion "v1.0.0"
#endif

#ifndef DistDir
  #define DistDir "..\dist\CodLab"
#endif

#define AppName "CoD Weapon Lab"
#define AppExeName "CodLab.exe"
#define AppPublisher "CoD Weapon Lab Contributors"
#define AppURL "https://github.com/FoxAndBirch/cod-weapon-lab"

[Setup]
AppId={{4C7F91A2-6B8E-4D1C-9E3A-7F5B2D8C6109}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
AppPublisherURL={#AppURL}
AppSupportURL={#AppURL}/issues
AppUpdatesURL={#AppURL}/releases
DefaultDirName={localappdata}\CodLab\app
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\release-out
OutputBaseFilename=CodLab-{#AppVersion}-Setup
SetupIconFile=..\codlab\web\static\weaponlab.ico
UninstallDisplayIcon={app}\{#AppExeName}
UninstallDisplayName={#AppName} {#AppVersion}
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
; Frozen PyInstaller one-dir application bundle
Source: "{#DistDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

; Documentation & OAT GPL-3.0 notice
Source: "..\README.md"; DestDir: "{app}"; Flags: ignoreversion skipifsourcedoesntexist
Source: "..\LICENSE"; DestDir: "{app}"; Flags: ignoreversion skipifsourcedoesntexist
Source: "..\tools\oat\README.md"; DestDir: "{app}"; DestName: "OAT-README.md"; Flags: ignoreversion skipifsourcedoesntexist
Source: "..\tools\oat\LICENSE"; DestDir: "{app}"; DestName: "OAT-LICENSE.txt"; Flags: ignoreversion skipifsourcedoesntexist

[Icons]
Name: "{userprograms}\{#AppName}\{#AppName}"; Filename: "{app}\{#AppExeName}"; WorkingDir: "{app}"
Name: "{userprograms}\{#AppName}\Uninstall {#AppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExeName}"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(AppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent

[Code]
const
  TH32CS_SNAPPROCESS = $00000002;
  INVALID_HANDLE_VALUE = $FFFFFFFF;

type
  TProcessEntry32W = record
    dwSize: DWORD;
    cntUsage: DWORD;
    th32ProcessID: DWORD;
    th32DefaultHeapID: Cardinal;
    th32ModuleID: DWORD;
    cntThreads: DWORD;
    th32ParentProcessID: DWORD;
    pcPriClassBase: Longint;
    dwFlags: DWORD;
    szExeFile: array[0..259] of WideChar;
  end;

function CreateToolhelp32Snapshot(dwFlags, th32ProcessID: DWORD): THandle;
  external 'CreateToolhelp32Snapshot@kernel32.dll stdcall';
function Process32FirstW(hSnapshot: THandle; var lppe: TProcessEntry32W): BOOL;
  external 'Process32FirstW@kernel32.dll stdcall';
function Process32NextW(hSnapshot: THandle; var lppe: TProcessEntry32W): BOOL;
  external 'Process32NextW@kernel32.dll stdcall';
function CloseHandle(hObject: THandle): BOOL;
  external 'CloseHandle@kernel32.dll stdcall';

{ Image-name-only process check via Toolhelp32 (never reads process command lines). }
function IsProcessRunning(const TargetExe: string): Boolean;
var
  Snap: THandle;
  Entry: TProcessEntry32W;
  ExeName: string;
  TargetLower: string;
  I: Integer;
begin
  Result := False;
  TargetLower := Lowercase(TargetExe);
  Snap := CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
  if Snap = INVALID_HANDLE_VALUE then
    Exit;
  try
    Entry.dwSize := SizeOf(Entry);
    if Process32FirstW(Snap, Entry) then
    begin
      repeat
        ExeName := '';
        for I := 0 to 259 do
        begin
          if Entry.szExeFile[I] = #0 then
            Break;
          ExeName := ExeName + Entry.szExeFile[I];
        end;
        if Lowercase(ExeName) = TargetLower then
        begin
          Result := True;
          Break;
        end;
        Entry.dwSize := SizeOf(Entry);
      until not Process32NextW(Snap, Entry);
    end;
  finally
    CloseHandle(Snap);
  end;
end;

function EnsureAppClosed(const ActionLabel: string): Boolean;
var
  Choice: Integer;
begin
  Result := True;
  while IsProcessRunning('{#AppExeName}') do
  begin
    Choice := MsgBox(
      '{#AppName} ({#AppExeName}) is currently running.' + #13#10 + #13#10 +
      'Please close {#AppName} before ' + ActionLabel + ', then click Retry.' + #13#10 +
      'Your saved mods in %LOCALAPPDATA%\CodLab\workspace will not be touched.',
      mbError, MB_RETRYCANCEL);
    if Choice = IDCANCEL then
    begin
      Result := False;
      Exit;
    end;
  end;
end;

function InitializeSetup(): Boolean;
begin
  Result := EnsureAppClosed('installing');
end;

function InitializeUninstall(): Boolean;
begin
  Result := EnsureAppClosed('uninstalling');
end;
