; Mihomo Core Windows 安装脚本 (Inno Setup 6)
#ifndef AppVersion
  #define AppVersion "2.1.0"
#endif
#ifndef StageDir
  #define StageDir "dist\MihomoCore"
#endif
#ifndef OutputName
  #define OutputName "MihomoCore-Win-Setup-" + AppVersion + "-x64"
#endif

[Setup]
AppId={{8D6E7B43-4F2B-4E1C-9D5E-2E7B8C5E1A90}
AppName=Mihomo Core
AppVersion={#AppVersion}
AppVerName=Mihomo Core {#AppVersion}
AppPublisher=techysy
AppPublisherURL=https://github.com/techysy/mihomo-core
AppSupportURL=https://github.com/techysy/mihomo-core/issues
AppUpdatesURL=https://github.com/techysy/mihomo-core/releases
DefaultDirName={localappdata}\Programs\Mihomo Core
DefaultGroupName=Mihomo Core
DisableProgramGroupPage=yes
LicenseFile=..\LICENSE
OutputDir=dist
OutputBaseFilename={#OutputName}
SetupIconFile=icon.ico
UninstallDisplayIcon={app}\MihomoCore.exe
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Additional shortcuts:"
Name: "autostart"; Description: "Launch Mihomo Core automatically at Windows login"; GroupDescription: "Startup:"

[Files]
Source: "{#StageDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\Mihomo Core"; Filename: "{app}\MihomoCore.exe"
Name: "{autodesktop}\Mihomo Core"; Filename: "{app}\MihomoCore.exe"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "MihomoCore"; ValueData: """{app}\MihomoCore.exe"""; Flags: uninsdeletevalue; Tasks: autostart

[Run]
Filename: "{app}\MihomoCore.exe"; Description: "Launch Mihomo Core"; Flags: nowait postinstall skipifsilent

[Code]
function InitializeSetup(): Boolean;
var
  ResultCode: Integer;
begin
  Exec('taskkill.exe', '/F /IM MihomoCore.exe /T', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Exec('taskkill.exe', '/F /IM mihomo.exe /T', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Sleep(400);
  Result := True;
end;

function InitializeUninstall(): Boolean;
var
  ResultCode: Integer;
begin
  Exec('taskkill.exe', '/F /IM MihomoCore.exe /T', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Exec('taskkill.exe', '/F /IM mihomo.exe /T', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Sleep(400);
  Result := True;
end;
