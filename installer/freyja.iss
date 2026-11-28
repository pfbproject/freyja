; Freyja - Windows installer (Inno Setup 6)
; Built by build.ps1, which prepares build\python (embedded Python + packages)
; and build\freyja (the program) first. Do not compile this file on its own.
;
; Two ways to install, chosen on one page:
;   Just this computer  (default)  Freyja runs for this PC only (127.0.0.1:8000), starts at Windows log-in,
;                                   opens in its own window from the desktop icon. Nothing on the network.
;   Server for my team             Freyja runs as soon as the computer starts (before anybody logs in),
;                                   answers the other laptops on https://<this computer>:8443 with its own
;                                   certificate, and the Windows firewall lets them in.
; The data lives in C:\ProgramData\Freyja\data and is NEVER removed by an uninstall or an update.
; An uninstall removes everything else: program, start-up entries, firewall rule, certificate.

#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif

[Setup]
AppId={{6B8E2F1C-4A7D-4E59-9C1B-F7E3A0D25C84}
AppName=Freyja
AppVersion={#AppVersion}
AppVerName=Freyja {#AppVersion}
AppPublisher=PFB Project LTD
AppPublisherURL=https://pfb-project.com
AppSupportURL=https://pfb-project.com
AppCopyright=Copyright (C) 2026 PFB Project LTD - GPL-3.0
DefaultDirName={autopf}\Freyja
DefaultGroupName=Freyja
DisableProgramGroupPage=yes
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
WizardStyle=modern
SetupIconFile=..\frontend\design\freyja.ico
UninstallDisplayIcon={app}\freyja\frontend\design\freyja.ico
LicenseFile=..\LICENSE
OutputDir=Output
OutputBaseFilename=Freyja-Setup-{#AppVersion}
Compression=lzma2/max
SolidCompression=yes
CloseApplications=no

[Messages]
WelcomeLabel2=This installs Freyja {#AppVersion}, a light, hands-on ERP: stock, purchasing, sales, manufacturing.%n%nNothing else is needed on this computer: Freyja brings everything with it.%n%nYour data is kept in C:\ProgramData\Freyja and is never removed by an update or an uninstall.

[Dirs]
Name: "{commonappdata}\Freyja"; Permissions: users-modify; Flags: uninsneveruninstall
Name: "{commonappdata}\Freyja\data"; Permissions: users-modify; Flags: uninsneveruninstall

[Files]
Source: "build\python\*"; DestDir: "{app}\python"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "build\freyja\*"; DestDir: "{app}\freyja"; Flags: ignoreversion recursesubdirs createallsubdirs

[INI]
Filename: "{app}\freyja\freyja.ini"; Section: "freyja"; Key: "mode"; String: "{code:ModeValue}"
Filename: "{app}\freyja\freyja.ini"; Section: "freyja"; Key: "port"; String: "{code:PortValue}"
Filename: "{app}\freyja\freyja.ini"; Section: "freyja"; Key: "data"; String: "{commonappdata}\Freyja\data"

[Icons]
Name: "{autodesktop}\Freyja"; Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\freyja\launcher.py"" open"; WorkingDir: "{app}\freyja"; IconFilename: "{app}\freyja\frontend\design\freyja.ico"; Comment: "Open Freyja"
Name: "{group}\Freyja"; Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\freyja\launcher.py"" open"; WorkingDir: "{app}\freyja"; IconFilename: "{app}\freyja\frontend\design\freyja.ico"; Comment: "Open Freyja"
Name: "{group}\Freyja data folder"; Filename: "{commonappdata}\Freyja\data"
Name: "{group}\Certificate for the laptops"; Filename: "{commonappdata}\Freyja\data\certs"; Check: IsTeam
Name: "{group}\User guide"; Filename: "{app}\freyja\docs\guide"
; Just this computer: Freyja starts quietly at log-in, so the icon opens it at once
Name: "{commonstartup}\Freyja (background)"; Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\freyja\launcher.py"" serve"; WorkingDir: "{app}\freyja"; IconFilename: "{app}\freyja\frontend\design\freyja.ico"; Check: IsLocal

[Run]
; stop a running copy (an update), then set things up for the chosen way
Filename: "{app}\python\python.exe"; Parameters: """{app}\freyja\launcher.py"" stop"; Flags: runhidden waituntilterminated; StatusMsg: "Stopping Freyja..."
; Server for my team: certificate, trusted on this computer, firewall, start at boot
Filename: "{app}\python\python.exe"; Parameters: """{app}\freyja\launcher.py"" cert"; Flags: runhidden waituntilterminated; StatusMsg: "Making the HTTPS certificate..."; Check: IsTeam
Filename: "{sys}\certutil.exe"; Parameters: "-addstore -f Root ""{commonappdata}\Freyja\data\certs\freyja-ca.cer"""; Flags: runhidden waituntilterminated; Check: IsTeam
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall delete rule name=""Freyja"""; Flags: runhidden waituntilterminated; Check: IsTeam
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall add rule name=""Freyja"" dir=in action=allow protocol=TCP localport={code:PortValue} profile=domain,private"; Flags: runhidden waituntilterminated; Check: IsTeam
Filename: "{sys}\schtasks.exe"; Parameters: "/Create /F /TN ""Freyja"" /SC ONSTART /RU SYSTEM /RL HIGHEST /TR ""\""{app}\python\pythonw.exe\"" \""{app}\freyja\launcher.py\"" serve"""; Flags: runhidden waituntilterminated; StatusMsg: "Starting Freyja with Windows..."; Check: IsTeam
Filename: "{sys}\schtasks.exe"; Parameters: "/Run /TN ""Freyja"""; Flags: runhidden waituntilterminated; Check: IsTeam
; Just this computer: start it now in the background
Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\freyja\launcher.py"" serve"; WorkingDir: "{app}\freyja"; Flags: nowait runasoriginaluser; Check: IsLocal
; last page
Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\freyja\launcher.py"" open"; WorkingDir: "{app}\freyja"; Description: "Open Freyja now"; Flags: postinstall nowait runasoriginaluser skipifsilent

[UninstallRun]
Filename: "{app}\python\python.exe"; Parameters: """{app}\freyja\launcher.py"" stop"; Flags: runhidden waituntilterminated; RunOnceId: "StopFreyja"
Filename: "{sys}\schtasks.exe"; Parameters: "/Delete /F /TN ""Freyja"""; Flags: runhidden waituntilterminated; RunOnceId: "DelTask"
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall delete rule name=""Freyja"""; Flags: runhidden waituntilterminated; RunOnceId: "DelFirewall"
; the certificate Freyja made for "Server for my team" (no error if there is none)
Filename: "{sys}\certutil.exe"; Parameters: "-delstore Root ""Freyja {computername}"""; Flags: runhidden waituntilterminated; RunOnceId: "DelCert"

[UninstallDelete]
Type: files; Name: "{app}\freyja\freyja.ini"
Type: filesandordirs; Name: "{app}\python"
Type: filesandordirs; Name: "{app}\freyja"

[Code]
var
  ModePage: TInputOptionWizardPage;

procedure InitializeWizard;
begin
  ModePage := CreateInputOptionPage(wpSelectDir,
    'How will Freyja be used?',
    'You can change this later by running the installer again. Your data is kept either way.',
    'Choose one:',
    True, False);
  ModePage.Add('Just this computer (recommended for one person)' + #13#10 +
               '    Freyja runs on this PC only and opens from the desktop icon. Nothing is shared on the network.' + #13#10);
  ModePage.Add('Server for my team' + #13#10 +
               '    This computer stays on and the other laptops use Freyja through the network (HTTPS, port 8443).' + #13#10 +
               '    Each laptop installs the Freyja certificate once (Start menu > Freyja > Certificate for the laptops).');
  if GetPreviousData('Mode', 'local') = 'team' then
    ModePage.SelectedValueIndex := 1
  else
    ModePage.SelectedValueIndex := 0;
end;

procedure RegisterPreviousData(PreviousDataKey: Integer);
var
  M: String;
begin
  if ModePage.SelectedValueIndex = 1 then M := 'team' else M := 'local';
  SetPreviousData(PreviousDataKey, 'Mode', M);
end;

function IsTeam: Boolean;
begin
  Result := ModePage.SelectedValueIndex = 1;
end;

function IsLocal: Boolean;
begin
  Result := not IsTeam;
end;

function ModeValue(Param: String): String;
begin
  if IsTeam then Result := 'team' else Result := 'local';
end;

function PortValue(Param: String): String;
begin
  if IsTeam then Result := '8443' else Result := '8000';
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Code: Integer;
begin
  { An update: stop the running Freyja first so its files can be replaced. }
  if FileExists(ExpandConstant('{app}\python\python.exe')) then
    Exec(ExpandConstant('{app}\python\python.exe'), '"' + ExpandConstant('{app}\freyja\launcher.py') + '" stop',
         '', SW_HIDE, ewWaitUntilTerminated, Code);
  { Switched from server to just this computer: remove the start-at-boot task and the firewall rule. }
  if IsLocal then begin
    Exec(ExpandConstant('{sys}\schtasks.exe'), '/Delete /F /TN "Freyja"', '', SW_HIDE, ewWaitUntilTerminated, Code);
    Exec(ExpandConstant('{sys}\netsh.exe'), 'advfirewall firewall delete rule name="Freyja"', '', SW_HIDE, ewWaitUntilTerminated, Code);
  end;
  { Switched to server: the per-user start at log-in would run a second copy. }
  if IsTeam then
    DeleteFile(ExpandConstant('{commonstartup}\Freyja (background).lnk'));
  Result := '';
end;

function UpdateReadyMemo(Space, NewLine, MemoUserInfoInfo, MemoDirInfo, MemoTypeInfo, MemoComponentsInfo,
  MemoGroupInfo, MemoTasksInfo: String): String;
begin
  Result := MemoDirInfo + NewLine + NewLine + 'Data folder:' + NewLine + Space + ExpandConstant('{commonappdata}\Freyja\data') + NewLine + NewLine;
  if IsTeam then
    Result := Result + 'Way of use:' + NewLine + Space + 'Server for my team - https://' + GetComputerNameString + ':8443'
  else
    Result := Result + 'Way of use:' + NewLine + Space + 'Just this computer - opens from the desktop icon';
end;
