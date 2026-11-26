; Native transactional backend. The visual frontend invokes this very silently.
; Requires Inno Setup 6.6+ (MulDiv); validated with the project's local ISCC.
#ifndef PayloadDir
  #ifdef APP_SOURCE
    #define PayloadDir APP_SOURCE
  #else
    #define PayloadDir SourcePath + "..\build-output\app\MusicFullBot-Rapido"
  #endif
#endif
#ifndef EngineOutputDir
  #define EngineOutputDir SourcePath + "..\build-output"
#endif
#ifndef EngineBaseName
  #define EngineBaseName "setup-engine"
#endif
#ifndef ProductVersion
  #define ProductVersion "3.2.3"
#endif
#ifdef QA_MODE
  #define ProductAppId "{C14CC9B5-86B8-4357-9CE0-E3F0610A73DC}"
  #define ProductMutex "Local\MusicFullBot.QA.Application"
  #define InstallerMutex "Local\MusicFullBot.QA.Setup"
  #define ProductDisplayName "MusicFull Bot QA"
#else
  #define ProductAppId "{B604FA9D-4822-4AFA-B881-858BDE571738}"
  #define ProductMutex "Local\MusicFullBot.Application"
  #define InstallerMutex "Local\MusicFullBot.Setup"
  #define ProductDisplayName "MusicFull Bot"
#endif
#ifnexist PayloadDir + "\MusicFullBot.exe"
  #error PayloadDir must contain the complete PyInstaller onedir application.
#endif

[Setup]
AppId={{#ProductAppId}
AppName={#ProductDisplayName}
AppVersion={#ProductVersion}
AppVerName={#ProductDisplayName} 3.2
VersionInfoVersion={#ProductVersion}.0
DefaultDirName={sd}\MusicFull Bot
DefaultGroupName=MusicFull Bot
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
UsePreviousAppDir=yes
UsePreviousTasks=no
DisableProgramGroupPage=yes
AllowNoIcons=no
AllowRootDirectory=no
DisableDirPage=auto
DisableReadyPage=yes
DisableFinishedPage=yes
DisableStartupPrompt=yes
Uninstallable=yes
UninstallDisplayName={#ProductDisplayName} 3.2
UninstallDisplayIcon={app}\MusicFullBot.exe
AppMutex={#ProductMutex}
SetupMutex={#InstallerMutex}
CloseApplications=yes
CloseApplicationsFilter=*.exe,*.dll,*.pyd
RestartApplications=no
AllowCancelDuringInstall=yes
AlwaysRestart=no
SetupLogging=yes
SetupIconFile={#SourcePath}..\..\assets\musicfull.ico
WizardStyle=modern
Compression=lzma2/fast
SolidCompression=yes
OutputDir={#EngineOutputDir}
OutputBaseFilename={#EngineBaseName}

[Languages]
Name: "brazilianportuguese"; MessagesFile: "compiler:Languages\BrazilianPortuguese.isl"

[Tasks]
Name: "desktopicon"; Description: "Criar atalho na área de trabalho"; Flags: unchecked

[Dirs]
Name: "{code:GetSongsBaseDirectory}"; Flags: uninsneveruninstall; BeforeInstall: BeginSongsDirectory
Name: "{code:GetSongsDirectory}"; Flags: uninsneveruninstall

[Files]
Source: "{#PayloadDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs; BeforeInstall: BeginFiles; AfterInstall: FileInstalled
; A native Unicode INI template ensures WritePrivateProfileString preserves
; user names / redirected Documents paths outside the active ANSI code page.
Source: "{#SourcePath}install-marker.ini"; DestDir: "{app}"; DestName: "musicfull-install.ini"; Flags: ignoreversion; BeforeInstall: BeginFiles; AfterInstall: FileInstalled

[INI]
Filename: "{app}\musicfull-install.ini"; Section: "MusicFullBot"; Key: "AppId"; String: "{{#ProductAppId}"; BeforeInstall: BeginConfiguration
Filename: "{app}\musicfull-install.ini"; Section: "MusicFullBot"; Key: "Version"; String: "{#ProductVersion}"
Filename: "{app}\musicfull-install.ini"; Section: "MusicFullBot"; Key: "Protocol"; String: "1"
Filename: "{app}\musicfull-install.ini"; Section: "MusicFullBot"; Key: "Executable"; String: "MusicFullBot.exe"
Filename: "{app}\musicfull-install.ini"; Section: "MusicFullBot"; Key: "SongsDirectory"; String: "{code:GetSongsDirectory}"; AfterInstall: SaveOwnedFileManifest

[Icons]
Name: "{code:GetStartMenuDir}\MusicFull Bot"; Filename: "{app}\MusicFullBot.exe"; WorkingDir: "{app}"; IconFilename: "{app}\MusicFullBot.exe"; AppUserModelID: "MusicFullBot.Desktop"; BeforeInstall: BeginShortcuts
Name: "{code:GetDesktopDir}\MusicFull Bot"; Filename: "{app}\MusicFullBot.exe"; WorkingDir: "{app}"; IconFilename: "{app}\MusicFullBot.exe"; AppUserModelID: "MusicFullBot.Desktop"; Tasks: desktopicon; BeforeInstall: BeginShortcuts

[UninstallDelete]
; This is installer-owned metadata only. Personal data/profiles/music are never
; deleted or recursively cleaned. The empty Documents songs directories persist.
Type: files; Name: "{app}\musicfull-install.ini"
Type: files; Name: "{app}\musicfull-owned-files.txt"

[Code]
const
  ProductId = '{#ProductAppId}';
  UninstallKey = 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{#ProductAppId}_is1';
  ApplicationMutex = '{#ProductMutex}';
  HexDigits = '0123456789abcdef';
var
  StatusPath, CancelPath, SessionId, QaRoot: String;
  CurrentPhase, CurrentMessage, NativeOperation: String;
  Sequence, CurrentProgress, TotalProgress, LastPercent: Integer;
  WizardReady, Completed, Finalizing, CancelRequested, CancelAccepted, CancelPosted: Boolean;
  OwnedFiles: TStringList;
  StartedFileCount: Integer;
  InstallIntegrityError: Boolean;
  TerminalStatusWriteError: Boolean;

function JsonQuote(const Value: String): String;
var
  I: Integer;
begin
  Result := '"';
  for I := 1 to Length(Value) do begin
    case Ord(Value[I]) of
      34: Result := Result + '\"';
      92: Result := Result + '\\';
      8: Result := Result + '\b';
      9: Result := Result + '\t';
      10: Result := Result + '\n';
      12: Result := Result + '\f';
      13: Result := Result + '\r';
    else
      if Ord(Value[I]) < 32 then
        Result := Result + '\u00' + HexDigits[(Ord(Value[I]) div 16) + 1] + HexDigits[(Ord(Value[I]) mod 16) + 1]
      else
        Result := Result + Value[I];
    end;
  end;
  Result := Result + '"';
end;

function Publish(const EventName: String): Boolean;
var
  Line, CurrentJson, TotalJson, PercentJson, CancelJson: String;
  Percent, Attempt: Integer;
  Encoded: AnsiString;
begin
  Sequence := Sequence + 1;
  CurrentJson := 'null'; TotalJson := 'null'; PercentJson := 'null';
  if TotalProgress > 0 then begin
    CurrentJson := IntToStr(CurrentProgress);
    TotalJson := IntToStr(TotalProgress);
    Percent := MulDiv(CurrentProgress, 100, TotalProgress);
    if Percent > 100 then Percent := 100;
    PercentJson := IntToStr(Percent);
  end;
  if Completed then PercentJson := '100';
  if Finalizing or Completed or CancelAccepted or CancelRequested then CancelJson := 'false' else CancelJson := 'true';
  Line := '{"schema":1,"session":' + JsonQuote(SessionId) + ',"sequence":' + IntToStr(Sequence) +
    ',"event":' + JsonQuote(EventName) + ',"phase":' + JsonQuote(CurrentPhase) +
    ',"message":' + JsonQuote(CurrentMessage) + ',"current":' + CurrentJson +
    ',"total":' + TotalJson + ',"percent":' + PercentJson + ',"cancelable":' + CancelJson +
    ',"native_operation":' + JsonQuote(NativeOperation) + '}';
  Encoded := UTF8Encode(Line + #13#10);
  Result := False; Attempt := 0;
  repeat
    Attempt := Attempt + 1;
    try
      Result := SaveStringToFile(StatusPath, Encoded, True);
    except
      Result := False;
    end;
    if not Result and (Attempt < 20) then begin
      { A failed write may have left a partial line. A retry starts a new line
        so a successful terminal record remains parseable after that fragment. }
      Encoded := UTF8Encode(#13#10 + Line + #13#10);
      Sleep(10);
    end;
  until Result or (Attempt >= 20);
  if not Result then Log('Could not append installation status after 20 attempts: ' + StatusPath);
end;

procedure SetPhase(const PhaseName, MessageText: String);
begin
  if (CurrentPhase <> PhaseName) or (CurrentMessage <> MessageText) then begin
    CurrentPhase := PhaseName; CurrentMessage := MessageText;
    Publish('state');
  end;
end;

function CancellationRequested: Boolean;
begin
  Result := (CancelPath <> '') and FileExists(CancelPath);
end;

procedure PollCancellation;
begin
  if CancellationRequested and not Finalizing and not Completed and not CancelPosted then begin
    CancelRequested := True;
    CancelPosted := True;
    { Inno 6.7.4 MainForm.Close explicitly requires a visible/focusable wizard.
      Finish this transaction hidden, then let the controller run the verified
      package uninstaller and restore the previous snapshot before reporting
      cancellation. Never expose a native wizard or terminate file mutations. }
    CurrentPhase := 'cancelling';
    CurrentMessage := 'Cancelamento solicitado. Finalizando a operação atual antes de reverter.';
    Publish('cancel_pending');
    Log('Cancellation queued for verified compensating uninstall after the native transaction.');
  end;
end;

function InitializeSetup: Boolean;
begin
  StatusPath := ExpandConstant('{param:MFSTATUS|}');
  CancelPath := ExpandConstant('{param:MFCANCEL|}');
  SessionId := ExpandConstant('{param:MFSESSION|}');
  QaRoot := ExpandConstant('{param:MFQAROOT|}');
  CurrentPhase := 'preparing'; CurrentMessage := 'Preparando o mecanismo de instalação.';
  LastPercent := -1;
  Result := (StatusPath <> '') and (CancelPath <> '') and (SessionId <> '') and (StatusPath <> CancelPath);
  if not Result then begin
    Log('MFSTATUS, MFCANCEL and MFSESSION are required. Use the MusicFull setup frontend.');
    Exit;
  end;
  Result := Publish('state');
#ifdef QA_MODE
  if (Length(QaRoot) < 3) or (QaRoot[2] <> ':') or (QaRoot[3] <> '\') then begin
    CurrentPhase := 'failed'; CurrentMessage := 'MFQAROOT absoluto é obrigatório neste mecanismo QA.';
    Publish('error'); Result := False;
  end;
#else
  if QaRoot <> '' then begin
    CurrentPhase := 'failed'; CurrentMessage := 'O mecanismo de produção não aceita MFQAROOT.';
    Publish('error'); Result := False;
  end;
#endif
  if Result and CancellationRequested then begin
    CancelRequested := True; CancelAccepted := True;
    CurrentPhase := 'cancelled'; CurrentMessage := 'Instalação cancelada antes de iniciar.';
    Publish('cancelled'); Result := False;
  end;
end;

procedure InitializeWizard;
begin
  WizardReady := True;
  OwnedFiles := TStringList.Create;
end;

function GetStartMenuDir(Param: String): String;
begin
#ifdef QA_MODE
  Result := AddBackslash(QaRoot) + 'shortcuts\start-menu';
#else
  Result := ExpandConstant('{userprograms}\MusicFull Bot');
#endif
end;

function GetDesktopDir(Param: String): String;
begin
#ifdef QA_MODE
  Result := AddBackslash(QaRoot) + 'shortcuts\desktop';
#else
  Result := ExpandConstant('{userdesktop}');
#endif
end;

function GetSongsBaseDirectory(Param: String): String;
begin
#ifdef QA_MODE
  Result := AddBackslash(QaRoot) + 'personal\Documents\MusicFull Bot';
#else
  Result := ExpandConstant('{userdocs}\MusicFull Bot');
#endif
end;

function GetSongsDirectory(Param: String): String;
begin
  Result := AddBackslash(GetSongsBaseDirectory('')) + 'songs';
end;

function IsBelow(const DirectoryName, ParentName: String): Boolean;
var
  Directory, Parent: String;
begin
  Directory := AddBackslash(ExpandFileName(DirectoryName));
  Parent := AddBackslash(ExpandFileName(ParentName));
  Result := (Length(Directory) > Length(Parent)) and
    (CompareText(Copy(Directory, 1, Length(Parent)), Parent) = 0);
end;

function DirectoryHasEntries(const DirectoryName: String): Boolean;
var
  Found: TFindRec;
begin
  Result := False;
  if FindFirst(AddBackslash(DirectoryName) + '*', Found) then begin
    try
      repeat
        if (Found.Name <> '.') and (Found.Name <> '..') then begin
          Result := True; Exit;
        end;
      until not FindNext(Found);
    finally
      FindClose(Found);
    end;
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  PreviousDir, Marker, UpgradeBackup, TargetDir: String;
begin
  Result := '';
#ifdef QA_MODE
  #ifdef QA_PREPARE_DELAY_MS
    Sleep({#QA_PREPARE_DELAY_MS});
  #endif
#endif
  if CancellationRequested then begin
    CancelRequested := True; CancelAccepted := True;
    CurrentPhase := 'cancelling'; CurrentMessage := 'Cancelando antes de alterar arquivos.';
    Publish('state'); Exit;
  end;
  if CheckForMutexes(ApplicationMutex) then
    Result := 'Feche o MusicFull Bot e tente novamente. Nenhum aplicativo será encerrado automaticamente.';
  TargetDir := ExpandFileName(WizardDirValue);
  Marker := AddBackslash(TargetDir) + 'musicfull-install.ini';
  if DirExists(TargetDir) and DirectoryHasEntries(TargetDir) then begin
    if (GetIniString('MusicFullBot', 'AppId', '', Marker) <> ProductId) or
        not FileExists(AddBackslash(TargetDir) + 'musicfull-owned-files.txt') then
      Result := 'A pasta escolhida já contém arquivos de origem desconhecida. Escolha uma pasta vazia.'
    else begin
      UpgradeBackup := ExpandConstant('{param:MFUPGRADEBACKUP|}');
      if (UpgradeBackup = '') or (GetIniString('UpgradeBackup', 'AppId', '', UpgradeBackup) <> ProductId) or
          (CompareText(AddBackslash(GetIniString('UpgradeBackup', 'InstallDir', '', UpgradeBackup)), AddBackslash(TargetDir)) <> 0) then
        Result := 'A atualização exige uma cópia de segurança válida. Execute o instalador visual completo novamente.';
    end;
  end;
#ifdef QA_MODE
  if not IsBelow(WizardDirValue, QaRoot) then
    Result := 'O destino QA deve ficar abaixo de MFQAROOT.';
#else
  if (CompareText(ExpandFileName(WizardDirValue), ExpandConstant('{localappdata}\MusicFull Bot')) = 0) or
      IsBelow(WizardDirValue, ExpandConstant('{localappdata}\MusicFull Bot')) or
      IsBelow(ExpandConstant('{localappdata}\MusicFull Bot'), WizardDirValue) then
    Result := 'A pasta de dados pessoais não pode ser usada para instalar o aplicativo.';
#endif
  if (CompareText(TargetDir, ExpandConstant('{win}')) = 0) or IsBelow(TargetDir, ExpandConstant('{win}')) or
      IsBelow(ExpandConstant('{win}'), TargetDir) then
    Result := 'A pasta do Windows e seus ancestrais não podem ser usados para instalar o aplicativo.';
  { Do not orphan the previous directory by moving an existing AppId implicitly. }
  if RegQueryStringValue(HKCU, UninstallKey, 'InstallLocation', PreviousDir) and (PreviousDir <> '') then
    if CompareText(AddBackslash(ExpandFileName(PreviousDir)), AddBackslash(ExpandFileName(WizardDirValue))) <> 0 then
      Result := 'Já existe uma instalação em ' + PreviousDir + '. Atualize na mesma pasta ou desinstale a anterior primeiro.';
  if Result <> '' then begin
    CurrentPhase := 'blocked'; CurrentMessage := Result; Publish('blocked');
  end else
    SetPhase('preparing', 'Verificando os arquivos em uso antes de instalar.');
end;

procedure BeginFiles;
begin
#ifdef QA_MODE
  #ifdef QA_FILE_DELAY_MS
    Sleep({#QA_FILE_DELAY_MS});
  #endif
#endif
  StartedFileCount := StartedFileCount + 1;
  if not CancelRequested then SetPhase('copying', 'Copiando os arquivos do aplicativo.');
  PollCancellation;
end;

procedure FileInstalled;
var
  Name, Prefix: String;
begin
  { Byte/operation progress is supplied by CurInstallProgressChanged, not by
    guessed time, a fabricated counter, or a count of wildcard entries. }
  { CurrentFilename is the destination TEMPLATE and may still contain constants.
    Expand it before comparing to the absolute authorized destination. }
  Name := ExpandConstant(CurrentFileName);
  Prefix := AddBackslash(ExpandConstant('{app}'));
  if CompareText(Copy(Name, 1, Length(Prefix)), Prefix) <> 0 then begin
    InstallIntegrityError := True;
    Log('Unexpected destination template: ' + CurrentFileName + '; expanded: ' + Name);
    RaiseException('O arquivo instalado está fora da pasta autorizada.');
  end;
  OwnedFiles.Add(Copy(Name, Length(Prefix) + 1, Length(Name)));
  PollCancellation;
end;

procedure SaveOwnedFileManifest;
begin
  if (OwnedFiles.Count <> StartedFileCount) or (OwnedFiles.IndexOf('MusicFullBot.exe') < 0) then begin
    InstallIntegrityError := True;
    Log('Incomplete owned-file manifest: started=' + IntToStr(StartedFileCount) + '; recorded=' + IntToStr(OwnedFiles.Count));
  end;
  if not SaveStringToFile(ExpandConstant('{app}\musicfull-owned-files.txt'), UTF8Encode(OwnedFiles.Text), False) then
  begin
    InstallIntegrityError := True;
    RaiseException('Não foi possível salvar o manifesto dos arquivos instalados.');
  end;
end;

procedure BeginConfiguration;
begin
  if not CancelRequested then SetPhase('configuring', 'Registrando os dados da instalação.');
  PollCancellation;
end;

procedure BeginSongsDirectory;
begin
  if not CancelRequested then SetPhase('preparing', 'Preparando sua pasta de músicas em Documentos: ' + GetSongsDirectory(''));
  PollCancellation;
end;

procedure BeginShortcuts;
begin
  if not CancelRequested then SetPhase('shortcuts', 'Criando os atalhos selecionados.');
  PollCancellation;
end;

procedure CurInstallProgressChanged(CurProgress, MaxProgress: Integer);
var
  Percent: Integer;
begin
  CurrentProgress := CurProgress; TotalProgress := MaxProgress;
  NativeOperation := WizardForm.StatusLabel.Caption;
  if MaxProgress > 0 then Percent := MulDiv(CurProgress, 100, MaxProgress) else Percent := -1;
  if Percent <> LastPercent then begin
    LastPercent := Percent; Publish('progress');
  end;
  PollCancellation;
end;

procedure CancelButtonClick(CurPageID: Integer; var Cancel, Confirm: Boolean);
begin
  { Once the installation commits, a late cancellation cannot undo it. }
  if Finalizing and not Completed then begin
    Cancel := False; Confirm := False; Exit;
  end;
  Cancel := True;
  Confirm := not CancelRequested;
  if not Completed then begin
    CancelAccepted := True;
    SetPhase('cancelling', 'Cancelando e revertendo as alterações pelo mecanismo nativo.');
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssInstall then begin
    if CancellationRequested then begin
      { Abort is documented to exit at ssInstall, before actual installation. }
      CancelRequested := True; CancelAccepted := True; Abort;
    end;
    SetPhase('copying', 'Instalando os arquivos do MusicFull Bot.');
  end else if CurStep = ssPostInstall then begin
    Finalizing := True;
    if CancelRequested then
      SetPhase('cancelling', 'Finalizando a operação atual antes de reverter a instalação.')
    else
      SetPhase('finalizing', 'Arquivos copiados. Confirmando a instalação e os atalhos.');
    if not FileExists(ExpandConstant('{app}\MusicFullBot.exe')) or
        not FileExists(ExpandConstant('{app}\musicfull-owned-files.txt')) then
      RaiseException('O executável instalado não foi encontrado. Consulte o log.');
  end else if CurStep = ssDone then begin
    if InstallIntegrityError then begin
      CurrentPhase := 'failed'; CurrentMessage := 'O manifesto dos arquivos instalados está incompleto. Consulte o log.';
      Publish('error'); Exit;
    end;
    Completed := True;
    if CancelRequested then begin
      CurrentPhase := 'cancelling'; CurrentMessage := 'A operação atual terminou; preparando a reversão da instalação.';
    end else begin
      CurrentPhase := 'completed'; CurrentMessage := 'O MusicFull Bot foi instalado.';
    end;
    if not Publish('completed') then begin
      TerminalStatusWriteError := True;
      Completed := False;
    end;
  end;
end;

function GetCustomSetupExitCode: Integer;
begin
  if InstallIntegrityError then Result := 11
  else if TerminalStatusWriteError then Result := 12
  else Result := 0;
end;

procedure DeinitializeSetup;
begin
  if OwnedFiles <> nil then OwnedFiles.Free;
  if (StatusPath = '') or Completed then Exit;
  if CancelAccepted then begin
    CurrentPhase := 'cancelled'; CurrentMessage := 'O mecanismo nativo encerrou o cancelamento.';
    Publish('cancelled');
  end else begin
    if CurrentPhase <> 'blocked' then begin
      CurrentPhase := 'failed'; CurrentMessage := 'A instalação não foi concluída. Consulte o log para detalhes.';
      Publish('error');
    end;
  end;
end;
