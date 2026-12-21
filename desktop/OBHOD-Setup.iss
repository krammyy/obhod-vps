#ifndef Version
  #error Pass /DVersion=<OBHOD version>
#endif
#ifndef FileVersion
  #define FileVersion Version
#endif
[Setup]
AppId={{67E88053-EC4B-45C1-B0A6-ED098EB25455}
AppName=OBHOD
AppVersion={#Version}
AppPublisher=OBHOD
DefaultDirName={autopf}\OBHOD
DisableDirPage=yes
UsePreviousAppDir=no
DefaultGroupName=OBHOD
DisableProgramGroupPage=yes
OutputDir=dist\installer
OutputBaseFilename=OBHOD-Setup-{#Version}
SetupIconFile=obhod.ico
UninstallDisplayIcon={app}\OBHOD.exe
ArchitecturesAllowed=x64os
ArchitecturesInstallIn64BitMode=x64os
MinVersion=10.0.17763
PrivilegesRequired=admin
WizardStyle=modern
Compression=lzma2
SolidCompression=yes
AppMutex=Local\OBHOD-VPS-GUI
CloseApplications=no
RestartApplications=no
VersionInfoVersion={#FileVersion}.0
VersionInfoProductName=OBHOD
VersionInfoProductTextVersion={#Version}

[Languages]
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; Flags: unchecked

[Files]
Source: "dist\setup-app\OBHOD.exe"; DestDir: "{app}"; Flags: ignoreversion
#ifdef BundleOpenVPN
Source: "vendor\openvpn-engine\bin\openvpn.exe"; DestDir: "{app}\openvpn\bin"; Flags: ignoreversion
Source: "vendor\openvpn-engine\bin\tapctl.exe"; DestDir: "{app}\openvpn\bin"; Flags: ignoreversion
Source: "vendor\openvpn-engine\bin\*.dll"; DestDir: "{app}\openvpn\bin"; Flags: ignoreversion
Source: "vendor\openvpn-engine\ssl\modules\legacy.dll"; DestDir: "{app}\openvpn\ssl\modules"; Flags: ignoreversion
Source: "vendor\openvpn-engine\license.txt"; DestDir: "{app}\openvpn"; Flags: ignoreversion
Source: "vendor\openvpn-driver\OemVista.inf"; DestDir: "{app}\openvpn\driver"; Flags: ignoreversion
Source: "vendor\openvpn-driver\tap0901.cat"; DestDir: "{app}\openvpn\driver"; Flags: ignoreversion
Source: "vendor\openvpn-driver\tap0901.sys"; DestDir: "{app}\openvpn\driver"; Flags: ignoreversion
#endif
Source: "openvpn-notice.txt"; DestDir: "{app}\openvpn"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\OBHOD"; Filename: "{app}\OBHOD.exe"; WorkingDir: "{app}"; AppUserModelID: "OBHOD.Client"
Name: "{autodesktop}\OBHOD"; Filename: "{app}\OBHOD.exe"; WorkingDir: "{app}"; AppUserModelID: "OBHOD.Client"; Tasks: desktopicon

[Registry]
Root: HKCR; Subkey: "obhod"; ValueType: string; ValueName: ""; ValueData: "URL:OBHOD Protocol"; Flags: uninsdeletekey
Root: HKCR; Subkey: "obhod"; ValueType: string; ValueName: "URL Protocol"; ValueData: ""
Root: HKCR; Subkey: "obhod\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: """{app}\OBHOD.exe"",0"
Root: HKCR; Subkey: "obhod\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\OBHOD.exe"" ""%1"""

[Run]
Filename: "{app}\OBHOD.exe"; Description: "{cm:LaunchProgram,OBHOD}"; Flags: nowait postinstall skipifsilent; Check: CanLaunch

[Code]
var DriverReady, DriverRestart: Boolean;

function IsWebView2Installed: Boolean;
var Ver: String;
begin
  Result := False;
  if RegQueryStringValue(HKLM, 'SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}', 'pv', Ver) and (Ver <> '') and (Ver <> '0.0.0.0') then
    Result := True
  else if RegQueryStringValue(HKLM, 'SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}', 'pv', Ver) and (Ver <> '') and (Ver <> '0.0.0.0') then
    Result := True
  else if RegQueryStringValue(HKCU, 'Software\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}', 'pv', Ver) and (Ver <> '') and (Ver <> '0.0.0.0') then
    Result := True;
end;

function IsVcRedistX64Installed: Boolean;
var Installed: Cardinal;
begin
  Result := RegQueryDWordValue(HKLM, 'SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64', 'Installed', Installed) and (Installed = 1);
end;

function DownloadWithFallback(PrimaryUrl, FallbackUrl, FileName: String): String;
var TmpFile: String;
begin
  Result := '';
  TmpFile := ExpandConstant('{tmp}\' + FileName);
  try
    DownloadTemporaryFile(PrimaryUrl, FileName, '', nil);
    if FileExists(TmpFile) then begin
      Result := TmpFile;
      exit;
    end;
  except
  end;
  try
    DownloadTemporaryFile(FallbackUrl, FileName, '', nil);
    if FileExists(TmpFile) then
      Result := TmpFile;
  except
  end;
end;

procedure EnsureDependencies;
var
  TmpFile: String;
  Code: Integer;
begin
  if not IsVcRedistX64Installed then begin
    WizardForm.StatusLabel.Caption := 'Установка Visual C++ Redistributable x64...';
    TmpFile := DownloadWithFallback(
      'https://github.com/krammyy/obhod-vps/releases/download/deps-windows/vc_redist.x64.exe',
      'https://aka.ms/vs/17/release/vc_redist.x64.exe',
      'vc_redist.x64.exe'
    );
    if TmpFile <> '' then
      Exec(TmpFile, '/install /quiet /norestart', '', SW_HIDE, ewWaitUntilTerminated, Code);
  end;

  if not IsWebView2Installed then begin
    WizardForm.StatusLabel.Caption := 'Загрузка и установка Microsoft Edge WebView2 Runtime...';
    TmpFile := DownloadWithFallback(
      'https://github.com/krammyy/obhod-vps/releases/download/deps-windows/MicrosoftEdgeWebView2RuntimeInstallerX64.exe',
      'https://go.microsoft.com/fwlink/p/?LinkId=2124703',
      'MicrosoftEdgeWebView2Setup.exe'
    );
    if TmpFile <> '' then
      Exec(TmpFile, '/silent /install', '', SW_HIDE, ewWaitUntilTerminated, Code)
    else
      SuppressibleMsgBox('Не удалось скачать Microsoft Edge WebView2 Runtime (нет интернета). OBHOD запустится в резервном режиме.', mbInformation, MB_OK, IDOK);
  end;
end;

function TapCtl: String;
begin
  Result := ExpandConstant('{app}\openvpn\bin\tapctl.exe');
end;

function AdapterGuid: String;
var Code, I, T: Integer; Outp: TExecOutput; Line, Rest: String;
begin
  Result := '';
  if not ExecAndCaptureOutput(TapCtl, 'list', '', SW_HIDE, ewWaitUntilTerminated, Code, Outp) then exit;
  if (Code <> 0) or Outp.Error then exit;
  for I := 0 to GetArrayLength(Outp.StdOut) - 1 do begin
    Line := Trim(Outp.StdOut[I]);
    T := Pos(#9, Line);
    if T <> 39 then continue;
    Rest := LowerCase(Copy(Line, T+1, Length(Line)));
    if (Rest = 'obhod openvpn' + #9 + 'root\tap0901') or (Rest = 'obhod openvpn' + #9 + 'tap0901') then begin
      Result := Copy(Line, 1, T-1);
      exit;
    end;
  end;
end;

procedure CurStepChanged(Step: TSetupStep);
var Code: Integer; Guid: String;
begin
  if Step <> ssPostInstall then exit;
  EnsureDependencies;
  if not FileExists(TapCtl) then begin
    DriverReady := True;
    exit;
  end;
  DriverReady := AdapterGuid <> '';
  if DriverReady then exit;
  if Exec(ExpandConstant('{sys}\pnputil.exe'), '/add-driver "' + ExpandConstant('{app}\openvpn\driver\OemVista.inf') + '"', '', SW_HIDE, ewWaitUntilTerminated, Code) then begin
    DriverRestart := Code = 3010;
    if (Code = 0) or DriverRestart then begin
      if Exec(TapCtl, 'create --name "OBHOD OpenVPN" --hwid root\tap0901', '', SW_HIDE, ewWaitUntilTerminated, Code) then begin
        Guid := AdapterGuid;
        DriverReady := Guid <> '';
        if DriverReady and (Code = 0) then
          RegWriteStringValue(HKLM, 'Software\OBHOD', 'OwnedTapGuid', Guid);
      end;
    end;
  end;
  if not DriverReady then
    SuppressibleMsgBox('Адаптер OBHOD OpenVPN не создан. Переустанови OBHOD с правами администратора. Другие протоколы доступны.', mbError, MB_OK, IDOK);
end;

function CanLaunch: Boolean;
begin
  Result := not DriverRestart;
end;

function NeedRestart: Boolean;
begin
  Result := DriverRestart;
end;

procedure CurUninstallStepChanged(Step: TUninstallStep);
var Code: Integer; Owned: String;
begin
  if Step <> usUninstall then exit;
  if RegQueryStringValue(HKLM, 'Software\OBHOD', 'OwnedTapGuid', Owned) then begin
    if (Length(Owned) = 38) and (LowerCase(Owned) = LowerCase(AdapterGuid)) then
      Exec(TapCtl, 'delete ' + Owned, '', SW_HIDE, ewWaitUntilTerminated, Code);
    RegDeleteValue(HKLM, 'Software\OBHOD', 'OwnedTapGuid');
  end;
end;
