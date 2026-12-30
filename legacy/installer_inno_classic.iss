; ============================================================
; installer.iss
; Open this in "Inno Setup Compiler" ON WINDOWS and Build > Compile (F9).
; ASSUMPTIONS:
;   - you already built dist\JellyfishPC\ (see 1_build_exe.bat)
;   - assets\logo.png exists NEXT TO THIS .iss FILE (square PNG) - it is
;     bundled directly from there into setup.exe (Flags: dontcopy), so you
;     can recompile the installer with a new logo WITHOUT rebuilding (or
;     copying anything into) dist\. If you don't have a logo, remove the
;     "LOGO" block below (marked with comments) - everything else still
;     works fine.
; ============================================================

#define MyAppName "Jellyfish Parental Controls"
#define MyAppExeName "JellyfishPC.exe"
#define MyAppVersion "1.2.6"
; Te same adresy co TERMS_URL / PRIVACY_URL w appwrite_wizard.py.
#define TermsUrl "https://jellyfish-controls.netlify.app/terms"
#define PrivacyUrl "https://jellyfish-controls.netlify.app/privacy"

[Setup]
AppId={{6C7C2B6E-6E2A-4B49-9B6A-JELLYFISHPC01}}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
DefaultDirName=C:\Program Files\Jellyfish Parental Controls
; Bez ponizszych dwoch linii Inno Setup domyslnie kompiluje/uruchamia
; instalator jako proces 32-bit. Taki proces, odwolujac sie do DOSLOWNEJ
; sciezki "C:\Program Files\..." (a nie stalej {pf}/{autopf}), jest przez
; Windows PO CICHU przekierowywany (WOW64 File System Redirection) do
; "C:\Program Files (x86)\...". Skoro paths.py w kodzie aplikacji ma
; DOKLADNIE tak samo zahardkodowany DATA_ROOT ("C:\Program Files\Jellyfish
; Parental Controls", patrz ten plik), a Watchdog/JellyfishPC.exe budowane
; sa (zwykle) jako 64-bit - bez wymuszenia trybu 64-bit tutaj instalator
; pisze pliki do (x86), podczas gdy 64-bitowy Watchdog patrzy na prawdziwy
; (nieprzekierowany) "C:\Program Files\..." - i widzi tam PUSTY/niekompletny
; folder, wiec folder_protect.protect_tree() od razu rezygnuje (patrz
; folder_protect.py: "jeszcze nie istnieje - pomijam"), nic nie jest
; blokowane, i folder logs\ nigdy nie powstaje. x64compatible = dziala na
; kazdym dzisiejszym Windows (w tym ARM64 przez emulacje) i jest zalecana
; przez dokumentacje Inno Setup 6.3+ wartoscia (zamiast starszego "x64").
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
DisableDirPage=yes
DisableWelcomePage=no
DefaultGroupName={#MyAppName}
PrivilegesRequired=admin
OutputBaseFilename=JellyfishSetup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={app}\{#MyAppExeName}

[Files]
Source: "dist\JellyfishPC\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
; ---- LOGO: bundled INTO the installer itself (not copied to {app}), so
;      it can be shown in the wizard BEFORE the destination files even
;      exist. "dontcopy" = goes into setup.exe's data, not left on disk
;      as a separate file after installation. NAPRAWA: brane PROSTO ze
;      zrodlowego folderu projektu "assets" (obok tego pliku .iss) -
;      NIE trzeba nic kopiowac do dist\ ani budowac .exe, zeby skompilowac
;      instalator ze zmienionym logo.
Source: "assets\logo.png"; Flags: dontcopy

[UninstallRun]
; Usuwamy tez stare nazwy zadan sprzed przejscia na architekture
; Watchdoga, zeby odinstalowanie starszej wersji (zaktualizowanej "w
; miejscu") nie zostawilo osieroconego zadania w Harmonogramie.
Filename: "{sys}\schtasks.exe"; Parameters: "/delete /tn ""JellyfishPCWatchdog"" /f"; Flags: runhidden
Filename: "{sys}\schtasks.exe"; Parameters: "/delete /tn ""JellyfishPCWatchdogLogon"" /f"; Flags: runhidden
Filename: "{sys}\schtasks.exe"; Parameters: "/delete /tn ""JellyfishPC"" /f"; Flags: runhidden
Filename: "{sys}\schtasks.exe"; Parameters: "/delete /tn ""JellyfishPCBroker"" /f"; Flags: runhidden

[Code]
{ SetTimer/KillTimer: Inno Setup's Pascal Script does NOT have a TTimer
  class (that's the "Unknown type TTimer" compile error). The correct,
  documented way to run something on an interval is calling the WinAPI
  SetTimer function directly, with its callback hooked up via
  CreateCallback - see Inno Setup's own docs, "Pascal Scripting:
  CreateCallback". }
function SetTimer(hWnd, nIDEvent, uElapse, lpTimerFunc: Longword): Longword;
  external 'SetTimer@user32.dll stdcall';
function KillTimer(hWnd, uIDEvent: Longword): Longword;
  external 'KillTimer@user32.dll stdcall';

var
  TermsPage: TWizardPage;
  InfoPage: TWizardPage;
  ChoicePage: TInputOptionWizardPage;
  TermsCheckBox: TNewCheckBox;
  PrivacyCheckBox: TNewCheckBox;
  PathEdit: TEdit;
  LogoImage: TBitmapImage;
  LogoPhase: Integer;
  ProgressPage: TOutputProgressWizardPage;
  ConfiguringActive: Boolean;
  DotPhase: Integer;
  PrevInstallDetected: Boolean;

{ ================= FORCE-CLEANUP OF A PREVIOUS INSTALL =================
  Odpowiednik reczne odpalanego przed kazda instalacja bloku:
    taskkill /IM JellyfishPC.exe /F
    taskkill /IM JellyfishPCWatchdog.exe /F
    taskkill /IM JellyfishPCBroker.exe /F
    schtasks /Delete /TN JellyfishPCWatchdog /F
    takeown /F "C:\Program Files\Jellyfish Parental Controls" /R /D Y
    icacls "C:\Program Files\Jellyfish Parental Controls" /reset /T /C
    rmdir /S /Q "C:\Program Files\Jellyfish Parental Controls"

  DLACZEGO TO JEST WAZNE (nie tylko kosmetyka): jesli stary
  JellyfishPCWatchdog.exe wciaz dziala w momencie gdy [Files] probuje go
  nadpisac, Windows trzyma na nim blokade (proces uzywa wlasnego pliku
  wykonywalnego) - kopiowanie po cichu sie nie udaje albo wymaga
  restartu, i zadanie w Harmonogramie dalej wskazuje na STARY .exe ze
  STARA logika, mimo ze "instalacja" zakonczyla sie bez bledu. To m.in.
  dlatego po aktualizacji potrafi wygladac, jakby nowy Watchdog "nie
  uruchamial JellyfishPC.exe" - bo to wcale nie jest nowy Watchdog.

  Kazdy z ponizszych krokow jest bezpieczny nawet jesli nie ma czego
  usuwac (SW_HIDE + ignorowanie ResultCode = zero okienek/bledow, gdy
  proces/zadanie/plik akurat nie istnieje - dokladnie zachowanie "pomija,
  jesli nie znajdzie"). }
procedure KillRunningProcesses();
var
  ResultCode: Integer;
begin
  { Ubij zywe procesy JUZ TERAZ (wolane od razu na starcie instalatora,
    zanim uzytkownik w ogole cokolwiek wybierze) - zeby .exe nigdy nie
    bylo zablokowane, ani przy kopiowaniu plikow, ani gdyby uzytkownik
    wybral pelna deinstalacje na stronie ponizej. Dokladnie ten sam
    zestaw procesow co Watchdog restartuje/nadzoruje - JellyfishPC.exe
    jest tu traktowany identycznie jak Watchdog/Broker, nie jako
    wyjatek. }
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/IM JellyfishPC.exe /F', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/IM JellyfishPCWatchdog.exe /F', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/IM JellyfishPCBroker.exe /F', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
end;

procedure CleanupPreviousInstall();
var
  ResultCode: Integer;
  AppDir: String;
begin
  AppDir := ExpandConstant('{pf}\Jellyfish Parental Controls');

  { 1) Na wszelki wypadek jeszcze raz - odswieza ten sam efekt co
       KillRunningProcesses (patrz wywolanie na starcie instalatora),
       gdyby uzytkownik zdazyl cos odpalic ponownie w trakcie
       przechodzenia przez kolejne strony kreatora. }
  KillRunningProcesses();

  { 2) Usun stare zadanie(a) Harmonogramu - zeby nic nie zdazylo odpalic
       ponownie procesu, ktory dopiero co zabilismy, zanim skonczymy. }
  Exec(ExpandConstant('{sys}\schtasks.exe'), '/Delete /TN JellyfishPCWatchdog /F', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Exec(ExpandConstant('{sys}\schtasks.exe'), '/Delete /TN JellyfishPCWatchdogLogon /F', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Exec(ExpandConstant('{sys}\schtasks.exe'), '/Delete /TN JellyfishPC /F', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Exec(ExpandConstant('{sys}\schtasks.exe'), '/Delete /TN JellyfishPCBroker /F', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);

  { 3) Jesli stary folder danych jeszcze istnieje (np. dlatego ze
       folder_protect.protect_tree zablokowal go dla zwyklych kont) -
       przejmij wlasnosc, zresetuj ACL i usun go calkowicie, zeby nowa
       instalacja zaczynala sie na czysto zamiast kopiowac sie NA
       zablokowane/czesciowo-stare pliki. }
  if DirExists(AppDir) then
  begin
    Exec(ExpandConstant('{sys}\takeown.exe'), '/F "' + AppDir + '" /R /D Y', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
    Exec(ExpandConstant('{sys}\icacls.exe'), '"' + AppDir + '" /reset /T /C', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
    // rmdir to wewnetrzna komenda cmd.exe, nie osobny .exe - stad wywolanie
    // przez stala {cmd} z parametrem /C.
    Exec(ExpandConstant('{cmd}'), '/C rmdir /S /Q "' + AppDir + '"', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  end;
end;

{ ================= DETECT A PREVIOUS INSTALL ================= }
function InitializeSetup(): Boolean;
begin
  Result := True;

  { Zabij ewentualne dzialajace procesy JUZ TERAZ, niezaleznie od tego co
    uzytkownik pozniej wybierze na stronie "juz zainstalowano" - patrz
    komentarz w KillRunningProcesses. }
  KillRunningProcesses();

  PrevInstallDetected := FileExists(ExpandConstant('{pf}\Jellyfish Parental Controls\unins000.exe'));
end;


{ ================= "I ACCEPT" CHECKBOXES ================= }
// Dalej jest aktywne dopiero po zaznaczeniu OBU zgod (regulamin + polityka
// prywatnosci).
procedure AcceptCheckBoxClick(Sender: TObject);
begin
  WizardForm.NextButton.Enabled := TermsCheckBox.Checked and PrivacyCheckBox.Checked;
end;

// Otwiera link w domyslnej przegladarce uzytkownika, ktory uruchomil
// instalator (ShellExecAsOriginalUser = bez uprawnien administratora, wiec
// Windows uzywa jego wlasnej domyslnej przegladarki i nie pokazuje okna
// wyboru aplikacji). Gdyby to sie nie udalo - zwykly ShellExec.
procedure OpenLink(const Url: String);
var
  ErrorCode: Integer;
begin
  if not ShellExecAsOriginalUser('open', Url, '', '', SW_SHOWNORMAL, ewNoWait, ErrorCode) then
    ShellExec('open', Url, '', '', SW_SHOWNORMAL, ewNoWait, ErrorCode);
end;

procedure TermsLinkClick(Sender: TObject);
begin
  OpenLink('{#TermsUrl}');
end;

procedure PrivacyLinkClick(Sender: TObject);
begin
  OpenLink('{#PrivacyUrl}');
end;

{ ================= ANIMATION: BREATHING LOGO + "WORKING..." DOTS =========
  One single WinAPI timer drives two small, lightweight animations (no
  external files/DLLs beyond user32.dll, which is already part of
  Windows):
    1. On the Welcome page: the logo gently grows/shrinks in a loop.
    2. While the "Configuring protection" progress page is shown: an
       animated "..." after its subtitle, so it visibly keeps "breathing"
       during the few seconds icacls/Task Scheduler setup takes.
  The procedure's signature MUST be exactly these 4 Longword parameters -
  that's the WinAPI TIMERPROC signature SetTimer requires. }
procedure MasterTimerProc(H, M, T, D: Longword);
var
  Delta: Integer;
  Dots: String;
begin
  if WizardForm = nil then Exit;

  if (LogoImage <> nil) and (WizardForm.CurPageID = wpWelcome) then
  begin
    LogoPhase := (LogoPhase + 1) mod 40;
    if LogoPhase < 20 then Delta := LogoPhase else Delta := 40 - LogoPhase;
    LogoImage.Width := ScaleX(96) + Delta;
    LogoImage.Height := ScaleY(96) + Delta;
    LogoImage.Left := (WizardForm.WelcomePage.Width - LogoImage.Width) div 2;
  end;

  if ConfiguringActive and (ProgressPage <> nil) then
  begin
    DotPhase := (DotPhase + 1) mod 12;
    case (DotPhase div 3) of
      0: Dots := '.';
      1: Dots := '..';
      2: Dots := '...';
    else
      Dots := '';
    end;
    ProgressPage.SetText('Setting up folder protection and autostart' + Dots, '');
  end;
end;

procedure InitializeWizard;
var
  InfoNoteLabel: TLabel;
  IntroLabel: TNewStaticText;
  TermsLink: TNewStaticText;
  PrivacyLink: TNewStaticText;
begin
  { ================= LOGO ON THE WELCOME PAGE ================= }
  ExtractTemporaryFile('logo.png');
  LogoImage := TBitmapImage.Create(WizardForm);
  LogoImage.Parent := WizardForm.WelcomePage;
  LogoImage.Width := ScaleX(96);
  LogoImage.Height := ScaleY(96);
  LogoImage.Top := ScaleY(20);
  LogoImage.Left := (WizardForm.WelcomePage.Width - LogoImage.Width) div 2;
  LogoImage.Stretch := True;
  try
    LogoImage.Bitmap.LoadFromFile(ExpandConstant('{tmp}\logo.png'));
  except
    { If this particular Inno Setup build can't load PNG (very old
      releases need BMP instead) - just skip showing the logo, everything
      else in the wizard still works. }
  end;

  LogoPhase := 0;
  DotPhase := 0;
  ConfiguringActive := False;
  { First argument 0 = "don't tie this timer to any specific window", 60 =
    roughly every 60ms (~16 frames/sec) - smooth, but light on the CPU. }
  SetTimer(0, 0, 60, CreateCallback(@MasterTimerProc));

  { ================= PAGE 0 (only if already installed) - REPAIR OR
    UNINSTALL? ================= Zamiast SuppressibleMsgBox (systemowe
    okienko "poza" instalatorem), to pytanie jest teraz zwykla strona
    kreatora, tak jak reszta (Terms of Service, Destination Location) -
    spojna z resztą UI i nie wyglada jak osobne, "urwane" powiadomienie.
    Tworzona zawsze, ale ShouldSkipPage nizej pomija ja calkowicie przy
    swiezej instalacji (PrevInstallDetected = False). }
  ChoicePage := CreateInputOptionPage(
    wpWelcome,
    'Existing Installation Detected',
    'Jellyfish Parental Controls is already installed on this computer.',
    'What would you like to do?',
    True, False
  );
  ChoicePage.Add('Repair / reinstall the application');
  ChoicePage.Add('Completely uninstall the application');
  ChoicePage.SelectedValueIndex := 0;

  { ================= PAGE 1 - TERMS OF SERVICE + PRIVACY POLICY =================
    Zamiast okna z wklejonym tekstem regulaminu: dwa osobne checkboxy z
    linkami (klikniecie w tekst otwiera dokument w przegladarce, sam
    checkbox trzeba zaznaczyc osobno - tak samo jak w kreatorze Appwrite
    w aplikacji). Obie zgody sa wymagane, zeby przejsc dalej. }
  TermsPage := CreateCustomPage(
    ChoicePage.ID,
    'Terms of Service and Privacy Policy',
    'Please read and accept both documents to continue installation.'
  );

  { Kolory z aplikacji (Inno uzywa BGR): akcent #7c3aed = $ED3A7C,
    tekst pomocniczy #64748b = $8B7464. }
  IntroLabel := TNewStaticText.Create(TermsPage);
  IntroLabel.Parent := TermsPage.Surface;
  IntroLabel.Left := ScaleX(0);
  IntroLabel.Top := ScaleY(10);
  IntroLabel.Width := TermsPage.SurfaceWidth;
  IntroLabel.AutoSize := False;
  IntroLabel.WordWrap := True;
  IntroLabel.Height := ScaleY(36);
  IntroLabel.Font.Name := 'Segoe UI';
  IntroLabel.Font.Size := 9;
  IntroLabel.Font.Color := $8B7464;
  IntroLabel.Caption := 'Click a link below to read the document in your web browser, then tick the box to accept it.';

  TermsCheckBox := TNewCheckBox.Create(TermsPage);
  TermsCheckBox.Parent := TermsPage.Surface;
  TermsCheckBox.Left := ScaleX(0);
  TermsCheckBox.Top := ScaleY(66);
  TermsCheckBox.Width := ScaleX(20);
  TermsCheckBox.Height := ScaleY(22);
  TermsCheckBox.Caption := '';
  TermsCheckBox.OnClick := @AcceptCheckBoxClick;

  TermsLink := TNewStaticText.Create(TermsPage);
  TermsLink.Parent := TermsPage.Surface;
  TermsLink.Left := ScaleX(26);
  TermsLink.Top := ScaleY(68);
  TermsLink.Caption := 'I accept the Terms of Service';
  TermsLink.Cursor := crHand;
  TermsLink.Font.Name := 'Segoe UI';
  TermsLink.Font.Size := 10;
  TermsLink.Font.Style := [fsUnderline];
  TermsLink.Font.Color := $ED3A7C;
  TermsLink.OnClick := @TermsLinkClick;

  PrivacyCheckBox := TNewCheckBox.Create(TermsPage);
  PrivacyCheckBox.Parent := TermsPage.Surface;
  PrivacyCheckBox.Left := ScaleX(0);
  PrivacyCheckBox.Top := ScaleY(106);
  PrivacyCheckBox.Width := ScaleX(20);
  PrivacyCheckBox.Height := ScaleY(22);
  PrivacyCheckBox.Caption := '';
  PrivacyCheckBox.OnClick := @AcceptCheckBoxClick;

  PrivacyLink := TNewStaticText.Create(TermsPage);
  PrivacyLink.Parent := TermsPage.Surface;
  PrivacyLink.Left := ScaleX(26);
  PrivacyLink.Top := ScaleY(108);
  PrivacyLink.Caption := 'I accept the Privacy Policy';
  PrivacyLink.Cursor := crHand;
  PrivacyLink.Font.Name := 'Segoe UI';
  PrivacyLink.Font.Size := 10;
  PrivacyLink.Font.Style := [fsUnderline];
  PrivacyLink.Font.Color := $ED3A7C;
  PrivacyLink.OnClick := @PrivacyLinkClick;

  { ================= PAGE 2 - INSTALLATION LOCATION ================= }
  InfoPage := CreateCustomPage(
    TermsPage.ID,
    'Destination Location',
    'Jellyfish Parental Controls will be installed into the target folder.'
  );

  InfoNoteLabel := TLabel.Create(InfoPage);
  InfoNoteLabel.Parent := InfoPage.Surface;
  InfoNoteLabel.Left := ScaleX(0);
  InfoNoteLabel.Top := ScaleY(10);
  InfoNoteLabel.Width := InfoPage.SurfaceWidth;
  InfoNoteLabel.Caption := 'Setup will install Jellyfish Parental Controls into the following folder:';
  InfoNoteLabel.Font.Name := 'Segoe UI';
  InfoNoteLabel.Font.Size := 9;

  PathEdit := TEdit.Create(InfoPage);
  PathEdit.Parent := InfoPage.Surface;
  PathEdit.Left := ScaleX(0);
  PathEdit.Top := ScaleY(35);
  PathEdit.Width := InfoPage.SurfaceWidth;
  PathEdit.Height := ScaleY(23);
  PathEdit.ReadOnly := True;
  PathEdit.Text := ExpandConstant('{pf}\Jellyfish Parental Controls');
  PathEdit.Font.Name := 'Segoe UI';
  PathEdit.Font.Size := 9;
  PathEdit.Font.Style := [fsBold];

  InfoNoteLabel := TLabel.Create(InfoPage);
  InfoNoteLabel.Parent := InfoPage.Surface;
  InfoNoteLabel.Left := ScaleX(0);
  InfoNoteLabel.Top := ScaleY(75);
  InfoNoteLabel.Width := InfoPage.SurfaceWidth;
  InfoNoteLabel.Caption := 'This location is fixed for security reasons and cannot be changed.';
  InfoNoteLabel.Font.Name := 'Segoe UI';
  InfoNoteLabel.Font.Size := 8;
  InfoNoteLabel.Font.Color := clGrayText;
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  if CurPageID = TermsPage.ID then
  begin
    WizardForm.NextButton.Enabled := TermsCheckBox.Checked and PrivacyCheckBox.Checked;
    WizardForm.BackButton.Enabled := False;
  end
  else if CurPageID = InfoPage.ID then
  begin
    WizardForm.NextButton.Enabled := True;
    WizardForm.BackButton.Enabled := False;
  end
  else
    WizardForm.BackButton.Enabled := True;
end;

{ Pomija strone "juz zainstalowano" calkowicie przy swiezej instalacji -
  wtedy PrevInstallDetected = False i uzytkownik od razu z Welcome
  przechodzi do Terms of Service, tak jak wczesniej. }
function ShouldSkipPage(PageID: Integer): Boolean;
begin
  Result := False;
  if (ChoicePage <> nil) and (PageID = ChoicePage.ID) and (not PrevInstallDetected) then
    Result := True;
end;

{ Obsluga wyboru na stronie "juz zainstalowano": Repair/Reinstall pozwala
  po prostu isc dalej (do Terms of Service, jak normalna instalacja) po
  posprzataniu starej instalacji; Uninstall uruchamia prawdziwy
  odinstalowywacz i konczy caly ten instalator BEZ instalowania czegokolwiek
  od nowa - bez zadnego dodatkowego okienka z pytaniem, bo wybor uzytkownik
  juz podjal na tej stronie. }
function NextButtonClick(CurPageID: Integer): Boolean;
var
  ResultCode: Integer;
begin
  Result := True;

  if (CurPageID = wpWelcome) and (not PrevInstallDetected) then
  begin
    // Swieza instalacja (bez wykrytego unins000.exe) - i tak sprzatamy
    // ewentualne osierocone zadania Harmonogramu/foldery z niepelnej
    // recznej instalacji sprzed tej zmiany (CleanupPreviousInstall jest
    // w pelni bezpieczna/no-op, jesli nie ma czego sprzatac).
    CleanupPreviousInstall();
  end;

  if (ChoicePage <> nil) and (CurPageID = ChoicePage.ID) then
  begin
    if ChoicePage.SelectedValueIndex = 1 then
    begin
      Exec(ExpandConstant('{pf}\Jellyfish Parental Controls\unins000.exe'),
           '', '', SW_SHOW, ewWaitUntilTerminated, ResultCode);
      Abort;
    end
    else
    begin
      CleanupPreviousInstall();
    end;
  end;
end;

{ ================= ACTUAL SETUP AFTER FILES ARE COPIED ================= }
// NOTE: as of the Watchdog architecture, folder permissions (icacls) are
// no longer set here at all - JellyfishPCWatchdog.exe sets them itself,
// every time it starts (folder_protect.protect_tree in watchdog_app.py),
// so they self-heal even if this installer step were ever skipped. This
// procedure's only job is registering ONE scheduled task, directly via
// schtasks.exe, pointing at the exe that got copied into the app folder
// above - no PowerShell, no Python, nothing that depends on what's
// installed on the target machine beyond Windows itself.
//
// IMPORTANT for future edits to comments in this [Code] section: use //
// line comments (like this whole note) whenever the text might contain
// a curly-brace constant placeholder or the star-paren sequence. Both
// of Inno's other comment styles close at the FIRST closing token they
// meet, not a matched pair, so writing either literal delimiter pattern
// inside them - even just as an example, even inside quotes - silently
// ends the comment early and turns the rest into code, producing a
// cascade of confusing errors ("BEGIN expected", "Syntax error") far
// from the real cause. // comments have no closing token to collide
// with, so they're the safe default for any comment discussing syntax.
procedure CurStepChanged(CurStep: TSetupStep);
var
  ResultCode: Integer;
  AppDir, WatchdogExe: String;
begin
  if CurStep = ssPostInstall then
  begin
    AppDir := ExpandConstant('{app}');
    WatchdogExe := AppDir + '\JellyfishPCWatchdog.exe';

    { Animated ("marquee" - indeterminate) progress page while the real
      setup work runs (Task Scheduler registration takes a few seconds) -
      a genuine, built-in Inno Setup animation, not just cosmetic filler;
      plus the animated "..." from MasterTimerProc above. }
    ProgressPage := CreateOutputProgressPage(
      'Configuring Protection',
      'Setting up folder permissions and autostart - this will take a few seconds...'
    );
    ProgressPage.ProgressBar.Style := npbstMarquee;
    ProgressPage.Show;
    ConfiguringActive := True;
    try
      { Remove any leftover tasks from a previous install (old Watchdog
        registration, or the pre-Watchdog JellyfishPC/JellyfishPCBroker
        pair) so we never end up with two competing processes. }
      Exec(ExpandConstant('{sys}\schtasks.exe'), '/delete /tn "JellyfishPCWatchdog" /f', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
      Exec(ExpandConstant('{sys}\schtasks.exe'), '/delete /tn "JellyfishPCWatchdogLogon" /f', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
      Exec(ExpandConstant('{sys}\schtasks.exe'), '/delete /tn "JellyfishPC" /f', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
      Exec(ExpandConstant('{sys}\schtasks.exe'), '/delete /tn "JellyfishPCBroker" /f', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);

      { TWO tasks, both SYSTEM/highest, both pointing at the same exe -
        JellyfishPCWatchdog.exe itself is protected against running twice
        at once (see the named-mutex check at the top of watchdog_app.py's
        main()), so it's safe to give it two independent chances to start:

        1) "onstart" - fires on a genuine cold boot / real Restart.
        2) "onlogon" - fires whenever ANY user logs on interactively.
           This is the important safety net: with Windows "Fast Startup"
           (on by default on most PCs), a plain Shut Down + power back on
           does NOT actually restart the kernel session - it resumes
           Session 0 from a hibernation image, and "onstart"-triggered
           tasks are skipped entirely in that case. A real interactive
           logon, however, always fires "onlogon" regardless of Fast
           Startup, so this guarantees the watchdog still comes up. }
      Exec(ExpandConstant('{sys}\schtasks.exe'),
        '/create /tn "JellyfishPCWatchdog" /tr "\"' + WatchdogExe + '\"" /sc onstart /ru SYSTEM /rl HIGHEST /f',
        '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
      Exec(ExpandConstant('{sys}\schtasks.exe'),
        '/create /tn "JellyfishPCWatchdogLogon" /tr "\"' + WatchdogExe + '\"" /sc onlogon /ru SYSTEM /rl HIGHEST /f',
        '', SW_HIDE, ewWaitUntilTerminated, ResultCode);

      { Start it right now so the parent doesn't have to reboot to see
        anything happen - within a few seconds it launches JellyfishPC.exe
        in this very session on its own. }
      Exec(ExpandConstant('{sys}\schtasks.exe'), '/run /tn "JellyfishPCWatchdog"', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
    finally
      ConfiguringActive := False;
      ProgressPage.Hide;
    end;
  end;
end;

{ ================= NAPRAWA: DEINSTALACJA NIE USUWA REALNIE PLIKOW ============
  Do tej pory deinstalator (wygenerowany domyslnie przez Inno Setup) usuwal
  TYLKO pliki, ktore SAM skopiowal podczas instalacji (sekcja [Files]) - i
  tylko wtedy, gdy katalog nadrzedny zostal w efekcie pusty. Wszystko, co
  aplikacja dopisala PO instalacji, zostawalo na dysku:
    - config (PIN rodzica, jezyk, accounts.json, firebase.json/polaczenie
      z Appwrite),
    - data/profiles (statystyki/limity kazdego dziecka),
    - logs WEWNATRZ katalogu docelowego, oraz CALKOWICIE OSOBNY katalog
      "C:\Program Files\Jellyfish Parental Controls Logs" (patrz
      paths.LOGS_PUBLIC_DIR) - Inno Setup nigdy nie wiedzial, ze ten
      katalog w ogole istnieje, bo nic z sekcji Files tam nie trafia,
    - wlasne pliki rodzica w assets (dzwonek.mp3/warn.mp3/logo.png/
      icon.ico, jesli podmienione).
  Do tego caly katalog docelowy jest zablokowany dla zwyklych kont przez
  folder_protect.py (Deny - zero dostepu), wiec nawet standardowe kasowanie
  plikow po cichu by sie nie udalo bez wczesniejszego przejecia
  wlasnosci/ACL - dokladnie tak samo jak przy CleanupPreviousInstall
  wyzej (ten sam takeown -> icacls -> rmdir), tyle ze tu wykonywane na
  samym koncu deinstalacji zamiast na poczatku nowej instalacji. }
procedure ForceDeleteTree(const Dir: String);
var
  ResultCode: Integer;
begin
  if not DirExists(Dir) then
    exit;
  Exec(ExpandConstant('{sys}\takeown.exe'), '/F "' + Dir + '" /R /D Y', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Exec(ExpandConstant('{sys}\icacls.exe'), '"' + Dir + '" /reset /T /C', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Exec(ExpandConstant('{cmd}'), '/C rmdir /S /Q "' + Dir + '"', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  ResultCode: Integer;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    { Ubij wszystko co jeszcze dziala, zeby nic nie trzymalo blokady na
      plikach ani nie odtworzylo ich chwile po skasowaniu (Watchdog sam
      restartuje JellyfishPC.exe, gdyby zdazyl to zrobic w trakcie
      kasowania - patrz watchdog_app.py). Zadania z Harmonogramu usuwa juz
      sekcja UninstallRun wyzej, ale to dzieje sie PRZED tym krokiem, wiec
      ewentualny juz-uruchomiony proces wciaz trzeba ubic osobno tutaj. }
    Exec(ExpandConstant('{sys}\taskkill.exe'), '/IM JellyfishPC.exe /F', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
    Exec(ExpandConstant('{sys}\taskkill.exe'), '/IM JellyfishPCWatchdog.exe /F', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
    Exec(ExpandConstant('{sys}\taskkill.exe'), '/IM JellyfishPCBroker.exe /F', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);

    { Katalog docelowy = "C:\Program Files\Jellyfish Parental Controls" -
      kod aplikacji I wszystkie dane razem (patrz paths.DATA_ROOT). }
    ForceDeleteTree(ExpandConstant('{app}'));

    { Osobny, publicznie-czytelny katalog logow - CELOWO poza katalogiem
      docelowym, patrz paths.LOGS_PUBLIC_DIR. Nazwa musi byc identyczna
      z ta stala. }
    ForceDeleteTree(ExpandConstant('{pf}\Jellyfish Parental Controls Logs'));
  end;
end;
