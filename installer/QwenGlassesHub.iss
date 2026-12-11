; Inno Setup 6 Script for 千问眼镜 AI 中枢 (Qwen Glasses Hub)
; Must remain UTF-8 with BOM for proper Chinese character rendering.

#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif
#ifndef StageDir
  #define StageDir "..\build\release_stage\QwenGlassesHub"
#endif
#ifndef AssetsDir
  #define AssetsDir "..\build\installer_assets"
#endif
#ifndef OutputDir
  #define OutputDir "..\release"
#endif
#ifndef BundleCloudflared
  #define BundleCloudflared "1"
#endif
#ifndef ChineseIslPath
  #define ChineseIslPath "ChineseSimplified.isl"
#endif

[Setup]
AppId={{8F6E2C4A-9B3D-4D71-A8E5-2C7F1B9D4E60}}
AppName=千问眼镜 AI 中枢
AppVersion={#AppVersion}
AppVerName=千问眼镜 AI 中枢 {#AppVersion}
AppPublisher=Qwen Glasses Hub
DefaultDirName={autopf}\QwenGlassesHub
DefaultGroupName=千问眼镜 AI 中枢
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
SetupIconFile={#AssetsDir}\app.ico
UninstallDisplayIcon={app}\QwenGlassesHub.exe
UninstallDisplayName=千问眼镜 AI 中枢
WizardImageFile={#AssetsDir}\wizard_large.bmp
WizardSmallImageFile={#AssetsDir}\wizard_small.bmp
InfoBeforeFile={#AssetsDir}\INSTALL_INFO_ZH.txt
OutputDir={#OutputDir}
OutputBaseFilename=QwenGlassesHub-Setup-{#AppVersion}-win64
VersionInfoVersion={#AppVersion}.0
VersionInfoCompany=Qwen Glasses Hub
VersionInfoDescription=千问眼镜 AI 中枢 安装程序
VersionInfoProductName=千问眼镜 AI 中枢
VersionInfoProductVersion={#AppVersion}
CloseApplications=yes
CloseApplicationsFilter=*.exe
RestartApplications=no

[Languages]
Name: "chinesesimplified"; MessagesFile: "{#ChineseIslPath}"

[Types]
Name: "full"; Description: "完整安装（推荐）"
Name: "compact"; Description: "精简安装（仅主程序）"
Name: "custom"; Description: "自定义安装"; Flags: iscustom

[Components]
Name: "main"; Description: "千问眼镜 AI 中枢 主程序"; Types: full compact custom; Flags: fixed
#if BundleCloudflared == "1"
Name: "cloudflared"; Description: "内置 Cloudflare 隧道工具 (cloudflared) — 推荐，免去国内下载失败"; Types: full custom
#endif

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加任务:"
Name: "autostart"; Description: "开机自动启动（最小化到系统托盘）"; GroupDescription: "附加任务:"; Flags: unchecked

[Files]
Source: "{#StageDir}\*"; DestDir: "{app}"; Excludes: "bin\cloudflared.exe"; Flags: ignoreversion recursesubdirs createallsubdirs; Components: main
#if BundleCloudflared == "1"
Source: "{#StageDir}\bin\cloudflared.exe"; DestDir: "{app}\bin"; Flags: ignoreversion; Components: cloudflared
#endif
Source: "{#AssetsDir}\.installed"; DestDir: "{app}"; Flags: ignoreversion; Components: main
Source: "..\README.md"; DestDir: "{app}"; Flags: ignoreversion; Components: main

[Icons]
Name: "{group}\千问眼镜 AI 中枢"; Filename: "{app}\QwenGlassesHub.exe"; IconFilename: "{app}\QwenGlassesHub.exe"
Name: "{group}\卸载 千问眼镜 AI 中枢"; Filename: "{uninstallexe}"
Name: "{autodesktop}\千问眼镜 AI 中枢"; Filename: "{app}\QwenGlassesHub.exe"; IconFilename: "{app}\QwenGlassesHub.exe"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "QwenGlassesHub"; ValueData: """{app}\QwenGlassesHub.exe"" --no-window"; Flags: uninsdeletevalue; Tasks: autostart

[Run]
Filename: "{app}\QwenGlassesHub.exe"; Description: "立即启动 千问眼镜 AI 中枢"; Flags: nowait postinstall skipifsilent

[Code]
procedure StopRunningApp();
var
  ResultCode: Integer;
begin
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/IM QwenGlassesHub.exe', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  if ResultCode = 0 then
  begin
    Sleep(1200);
    Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /T /IM QwenGlassesHub.exe', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
    Sleep(400);
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  if FileExists(ExpandConstant('{app}\QwenGlassesHub.exe')) then
    StopRunningApp();
  Result := '';
end;

function InitializeUninstall(): Boolean;
begin
  StopRunningApp();
  Result := True;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  UserDataDir: String;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    if RegValueExists(HKEY_CURRENT_USER, 'Software\Microsoft\Windows\CurrentVersion\Run', 'QwenGlassesHub') then
      RegDeleteValue(HKEY_CURRENT_USER, 'Software\Microsoft\Windows\CurrentVersion\Run', 'QwenGlassesHub');

    UserDataDir := ExpandConstant('{localappdata}\QwenGlassesHub');
    if (not UninstallSilent) and DirExists(UserDataDir) then
    begin
      if MsgBox('是否同时删除本地配置文件、任务数据库和日志？' + #13#10 + #13#10 + UserDataDir + #13#10 + #13#10 + '如果您计划稍后重装或升级，建议选择“否”以保留数据。', mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
        DelTree(UserDataDir, True, True, True);
    end;
  end;
end;
