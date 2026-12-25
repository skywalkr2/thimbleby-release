#ifndef AppVersion
  #error Supply AppVersion
#endif
#ifndef WindowsVersion
  #error Supply WindowsVersion
#endif
#ifndef AppPublisher
  #error Supply AppPublisher
#endif
#ifndef AppCopyright
  #error Supply AppCopyright
#endif
#ifndef SourceDir
  #error Supply SourceDir
#endif
#ifndef IconFile
  #error Supply IconFile
#endif
#ifndef OutputDir
  #error Supply OutputDir
#endif
#ifndef ImageDir
  #error Supply ImageDir
#endif
#ifndef SizeMB
  #error Supply SizeMB
#endif

[Setup]
AppId={{8B79A062-067C-46D5-94D7-A27CBAA00C33}
AppName=Thimbleby
AppVersion={#AppVersion}
AppPublisher={#AppPublisher}
VersionInfoCompany={#AppPublisher}
VersionInfoCopyright={#AppCopyright}
VersionInfoVersion={#WindowsVersion}.0
DefaultDirName={localappdata}\Programs\Thimbleby
DefaultGroupName=Thimbleby
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir={#OutputDir}
OutputBaseFilename=Thimbleby-{#AppVersion}-windows-x64-setup
Compression=lzma2
SolidCompression=yes
UninstallDisplayIcon={app}\Thimbleby.exe
SetupIconFile={#IconFile}
CloseApplications=yes
RestartApplications=no
; Three pages say something: Welcome, a couple of choices (which ends in Install), and Installed. There is no licence
; page, no folder page, no Start-menu group page and no ready page.
WizardStyle=modern
; The modern style hides the Welcome page unless asked; the target's Welcome page carries the three facts.
DisableWelcomePage=no
WizardImageFile={#ImageDir}\side.bmp,{#ImageDir}\side@2x.bmp
WizardSmallImageFile={#ImageDir}\small.bmp,{#ImageDir}\small@2x.bmp
DisableDirPage=yes
DisableProgramGroupPage=yes
DisableReadyPage=yes
ShowLanguageDialog=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

; Every line the setup and the uninstaller say is here. The folder the work stays in is named as the person sees it.
[Messages]
WelcomeLabel1=Install Thimbleby
WelcomeLabel2=Your own assistant for the to-dos hiding in your mail and calendar. It runs on this computer and opens in its own window.%n%nFor you only. No administrator password.%n%nAbout a minute, and {#SizeMB} MB of space.%n%nYour work is kept in its own folder. Removing the app never deletes it.
WizardSelectTasks=A couple of choices
SelectTasksDesc=You can change both later.
SelectTasksLabel2=Starting when you sign in is off until you turn it on: Thimbleby then waits quietly in the tray until you open it. It's always in the Start menu too.
WizardInstalling=Installing
InstallingLabel=Installing Thimbleby...
FinishedHeadingLabel=Thimbleby is installed
FinishedLabel=It's in your Start menu. Setup continues in Thimbleby's window and takes about 15 minutes. You can stop and come back.
FinishedLabelNoIcons=It's in your Start menu. Setup continues in Thimbleby's window and takes about 15 minutes. You can stop and come back.
ConfirmUninstall=Remove Thimbleby from this computer?%n%nYour work stays in AppData\Local\Thimbleby: your workspace, backups and saved keys. Installing again picks it up.%n%nTo delete your work too, open Thimbleby first and use Settings > Advanced > Delete everything.
UninstalledAll=Thimbleby was removed from this computer. Your work is still in AppData\Local\Thimbleby.
UninstalledMost=Thimbleby was removed from this computer. Your work is still in AppData\Local\Thimbleby.
ButtonInstall=Install
ButtonFinish=Finish

[CustomMessages]
english.TaskDesktop=Put Thimbleby on the desktop
english.TaskSignIn=Start Thimbleby when I sign in to Windows
english.InstallsTo=Installs to %1
english.RunNow=Open Thimbleby now
english.WorkStaysTitle=Thimbleby was removed
english.WorkStaysText=Your work is still in AppData\Local\Thimbleby.
english.OpenWorkFolder=Open the folder
english.CloseButton=Close
english.RemoveTitle=Remove Thimbleby from this computer?
english.RemoveText=Your work stays in AppData\Local\Thimbleby: your workspace, backups and saved keys. Installing again picks it up.%n%nTo delete your work too, open Thimbleby first and use Settings > Advanced > Delete everything.
english.RemoveButton=Remove the app
english.KeepButton=Keep the app
english.StillOpen=Thimbleby is still open and did not close when asked. Choose Quit on its icon in the tray by the clock, then try again.
english.NeedsWebView=Thimbleby shows its window with the Microsoft Edge WebView2 Runtime, which this computer doesn't have. Install it from https://developer.microsoft.com/microsoft-edge/webview2/ and run this setup again.%n%nOpen that page now?

[Tasks]
Name: "desktopicon"; Description: "{cm:TaskDesktop}"; Flags: checkedonce
Name: "signin"; Description: "{cm:TaskSignIn}"; Flags: unchecked

[InstallDelete]
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\Thimbleby"; Filename: "{app}\Thimbleby.exe"; WorkingDir: "{app}"
Name: "{autodesktop}\Thimbleby"; Filename: "{app}\Thimbleby.exe"; Tasks: desktopicon; WorkingDir: "{app}"

; The same run key and value the app's own "Start when I sign in" writes (engine/login_item.py), with the same quoting,
; so the two never disagree.
[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "Thimbleby"; ValueData: """{app}\Thimbleby.exe"" ""--at-login"""; Tasks: signin; Flags: uninsdeletevalue

[Run]
Filename: "{app}\Thimbleby.exe"; Description: "{cm:RunNow}"; Flags: nowait postinstall skipifsilent

[Code]
const
  { The mark a running copy holds while its process lives (engine/launcher.py, RUNNING_MARK). }
  RunningMark = 'ThimblebyRunning';
  { Where Microsoft's installer keeps the WebView2 Runtime's version, for the computer and for the account. }
  WebViewClient = 'Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}';
  WebViewPage = 'https://developer.microsoft.com/microsoft-edge/webview2/';

function WebViewIn(RootKey: Integer; Key: String): Boolean;
var
  Version: String;
begin
  Result := RegQueryStringValue(RootKey, Key, 'pv', Version) and (Version <> '') and (Version <> '0.0.0.0');
end;

{ The app draws its window with the WebView2 Runtime and can't without it, so Setup stops before it changes anything. }
function InitializeSetup: Boolean;
var
  ErrorCode: Integer;
begin
  Result := WebViewIn(HKEY_LOCAL_MACHINE, 'SOFTWARE\WOW6432Node\' + WebViewClient)
    or WebViewIn(HKEY_CURRENT_USER, 'Software\' + WebViewClient);
  if not Result then
  begin
    Log('The WebView2 Runtime was not found.');
    if SuppressibleMsgBox(CustomMessage('NeedsWebView'), mbCriticalError, MB_YESNO, IDNO) = IDYES then
      ShellExec('open', WebViewPage, '', '', SW_SHOWNORMAL, ewNoWait, ErrorCode);
  end;
end;

{ Ask a running copy to quit as its own menu's Quit does, so its work is saved and nothing holds its files. Only a copy
  that holds the mark is asked: an earlier version doesn't know the word and would open instead. True once none runs. }
function AppHasQuit: Boolean;
var
  ErrorCode, I: Integer;
begin
  if CheckForMutexes(RunningMark) then
  begin
    if not Exec(ExpandConstant('{app}\Thimbleby.exe'), '--quit', '', SW_HIDE, ewWaitUntilTerminated, ErrorCode) then
      Log('The installed app could not be started to ask the running copy to quit.')
    else
      Log('The running copy was asked to quit; the answer was ' + IntToStr(ErrorCode) + '.');
    { The work has ended by now; its window's process follows in a moment. }
    for I := 1 to 60 do
      if CheckForMutexes(RunningMark) then
        Sleep(250);
  end;
  Result := not CheckForMutexes(RunningMark);
end;

{ Asked only once the person chose Install. A text here is shown, and Setup stops there with nothing changed. }
function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := '';
  if not AppHasQuit then
    Result := CustomMessage('StillOpen');
end;

procedure InitializeWizard;
var
  Note: TNewStaticText;
begin
  { The folder, as a line of text and no picker, under the two choices. }
  WizardForm.TasksList.Height := WizardForm.TasksList.Height - ScaleY(32);
  Note := TNewStaticText.Create(WizardForm);
  Note.Parent := WizardForm.SelectTasksPage;
  Note.AutoSize := False;
  Note.WordWrap := True;
  Note.Left := WizardForm.TasksList.Left;
  Note.Width := WizardForm.TasksList.Width;
  Note.Top := WizardForm.TasksList.Top + WizardForm.TasksList.Height + ScaleY(8);
  Note.Height := ScaleY(24);
  Note.Caption := FmtMessage(CustomMessage('InstallsTo'), [WizardDirValue]);
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  { With no ready page, the choices page is the last before the files are copied: its button says Install. }
  if CurPageID = wpSelectTasks then
    WizardForm.NextButton.Caption := SetupMessage(msgButtonInstall);
end;

{ The entry Windows lists for removal runs the uninstaller silent, which skips Inno's own confirmation (a system Yes and No
  box no message reaches); the question is asked here instead, with its own two buttons. The marker says a person is
  removing the app, so a silent removal by an administrator's script asks and shows nothing. }
function AskedFirst: Boolean;
var
  I: Integer;
begin
  Result := False;
  for I := 1 to ParamCount do
    if CompareText(ParamStr(I), '/ASKFIRST') = 0 then
      Result := True;
end;

function InitializeUninstall: Boolean;
var
  Labels: TArrayOfString;
  Answer: Integer;
begin
  Result := True;
  if AskedFirst then
  begin
    SetArrayLength(Labels, 2);
    Labels[0] := CustomMessage('RemoveButton');
    Labels[1] := CustomMessage('KeepButton');
    Answer := TaskDialogMsgBox(CustomMessage('RemoveTitle'), CustomMessage('RemoveText'), mbConfirmation, MB_YESNO, Labels, 0);
    Result := Answer = IDYES;
  end;
end;

{ Setup writes the entry's uninstall command when the files are in place; once it is done the command gains the two
  switches, so removing from Windows' own list asks first and removes silently. }
procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssDone then
    RegWriteStringValue(HKEY_CURRENT_USER, 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{8B79A062-067C-46D5-94D7-A27CBAA00C33}_is1',
      'UninstallString', '"' + ExpandConstant('{uninstallexe}') + '" /SILENT /ASKFIRST');
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Labels: TArrayOfString;
  ErrorCode: Integer;
begin
  SetArrayLength(Labels, 2);
  { After the person said to remove the app, and before anything is removed. }
  if CurUninstallStep = usAppMutexCheck then
    while not AppHasQuit do
      if SuppressibleMsgBox(CustomMessage('StillOpen'), mbError, MB_RETRYCANCEL, IDCANCEL) <> IDRETRY then
        Abort;
  { Whichever way "start at sign-in" was turned on, removing the app leaves no entry that points at nothing. }
  if CurUninstallStep = usPostUninstall then
    RegDeleteValue(HKEY_CURRENT_USER, 'Software\Microsoft\Windows\CurrentVersion\Run', 'Thimbleby');
  { The last page links the folder the work stays in. The folder is only opened, never changed. }
  if (CurUninstallStep = usDone) and AskedFirst then
  begin
    Labels[0] := CustomMessage('OpenWorkFolder');
    Labels[1] := CustomMessage('CloseButton');
    if TaskDialogMsgBox(CustomMessage('WorkStaysTitle'), CustomMessage('WorkStaysText'), mbInformation, MB_YESNO, Labels, 0) = IDYES then
      ShellExec('open', ExpandConstant('{localappdata}\Thimbleby'), '', '', SW_SHOWNORMAL, ewNoWait, ErrorCode);
  end;
end;
