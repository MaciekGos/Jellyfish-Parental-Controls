# ============================================================
# 2_protect_and_schedule.ps1
# Called automatically by installer.iss during install (compiled .exe
# flow). Can ALSO be called directly from autostart_setup.bat for the
# raw Python-source dev flow (see the WorkDir/PythonwExe params below) -
# the icacls/scheduled-task logic is shared between both flows so it
# only has to be gotten right in one place.
#
# Can also be run manually, but ALWAYS as Administrator (PowerShell ->
# Run as administrator), otherwise icacls/Register-ScheduledTask will
# fail.
# ============================================================
param(
    [string]$AppDir     = "C:\Program Files\Jellyfish Parental Controls",
    [string]$ExeName    = "JellyfishPC.exe",
    # --- Poniższe trzy parametry są OPCJONALNE i istnieją wyłącznie dla
    # wywołania z autostart_setup.bat (praca na surowym kodzie źródłowym,
    # bez budowania .exe). installer.iss NIGDY ich nie przekazuje, więc
    # domyślne wartości odtwarzają dokładnie dawne zachowanie tego skryptu
    # (WorkDir = AppDir, uruchamiany plik = $AppDir\$ExeName) - zero
    # ryzyka regresji dla istniejącego przepływu instalator+.exe.
    [string]$WorkDir    = $AppDir,   # folder z faktycznie URUCHAMIANĄ rzeczą (dla .exe: ten sam co AppDir; dla źródła: folder z main.py)
    [string]$PythonwExe = "",        # jeśli podane: planujemy "pythonw.exe main.py" z $WorkDir zamiast $AppDir\$ExeName
    [string]$TaskName   = "JellyfishPC",
    [string]$BrokerTaskName = "JellyfishPCBroker",
    [string]$BrokerExeName  = "JellyfishPCBroker.exe",  # tylko dla przepływu skompilowanego .exe (patrz sekcja BROKER TASK)
    [switch]$PermissionsOnly         # jeśli ustawione: tylko icacls (krok 1+1b+1c), pomijamy rejestrację zadań (używane przez install.bat)
)

$ErrorActionPreference = "Stop"
$ExePath = Join-Path $WorkDir $ExeName

Write-Host "Folder danych (chroniony):  $AppDir"
Write-Host "Folder uruchamianego kodu:  $WorkDir"
if ($PythonwExe -ne "") {
    Write-Host "Uruchamiane przez:          $PythonwExe main.py"
} else {
    Write-Host "Uruchamiany plik:           $ExePath"
}

# --------------------------------------------------------------
# 1) FOLDER PERMISSIONS (icacls)
#    Standard (non-admin) accounts - i.e. the child's account - get NO
#    ability to browse/list the folder's contents, and NO write/delete
#    rights anywhere in it. They only get enough rights to RUN the exe
#    and its files via their already-known path (needed because the app
#    must run inside the child's own logon session to show any window at
#    all - see the "Session 0 isolation" explanation from our chat).
#
#    How this works technically:
#      - Every FOLDER in the tree: Standard Users get ONLY (X) = traverse,
#        NOT (RD) = list/read-data. So Explorer/dir won't show what's
#        inside any of these folders to a standard account.
#      - Every FILE in the tree: Standard Users get Read & Execute, via an
#        ACE that is (OI)(CI)(IO) - "Inherit Only": it does not apply to
#        the folder object itself (so it doesn't grant listing there),
#        it only lands on files/subfolders as it propagates down, and on
#        subfolders it stays Inherit-Only too, so listing stays blocked
#        at every level while files remain readable/executable directly.
#    SYSTEM and Administrators keep full, normal control.
#
#    NOTE: this is a stricter variant than a plain Read&Execute grant on
#    the whole folder. If it ever causes the app to fail to start under
#    the child's account (e.g. an unusual antivirus/EDR interaction), the
#    safe fallback is to drop "(IO)" from the Users grant below, which
#    goes back to plain Read&Execute (browsable, but still not
#    writable/deletable) for everyone.
# --------------------------------------------------------------
Write-Host "`nSetting folder permissions (icacls)..."

icacls "$AppDir" /inheritance:r | Out-Null
icacls "$AppDir" /grant:r "SYSTEM:(OI)(CI)F" | Out-Null
icacls "$AppDir" /grant:r "*S-1-5-32-544:(OI)(CI)F" | Out-Null         # Administrators (locale-independent SID)
icacls "$AppDir" /grant:r "*S-1-5-32-545:(OI)(CI)(IO)(RX)" | Out-Null  # Users: files get Read+Execute, folders stay non-listable
icacls "$AppDir" /grant "*S-1-5-32-545:(X)" | Out-Null                 # Users: traverse the top folder itself (no listing)

Write-Host "[OK] Permissions set - standard accounts cannot browse, write, or delete anything here."

# --------------------------------------------------------------
# 1b) WYJĄTEK: data\profiles
#     Tu program zapisuje bieżący, zużyty dzisiaj czas KAŻDEGO konta -
#     zapisuje go proces działający NA KONCIE DZIECKA (bo to dziecko jest
#     zalogowane, gdy zegar tyka), więc to konto MUSI mieć prawo zapisu
#     w tym jednym podfolderze, inaczej co kilka sekund dostanie
#     "Permission denied" przy próbie zapisania własnego licznika - a
#     ponieważ timer_engine.py nie łapie tego wyjątku, cichutko ubiłoby to
#     wątek odliczający czas i limity przestałyby w ogóle działać.
#
#     Świadomy kompromis: przyznajemy tu grupie "Users" pełne Modify
#     (odczyt/zapis/tworzenie/kasowanie), a NIE samo Read+Execute jak
#     wyżej. Oznacza to, że technicznie obeznane dziecko, które ZNA
#     dokładną nazwę pliku (SID, nic czytelnego), mogłoby rączką
#     podejrzeć/zmienić SWÓJ zapisany czas albo - jeśli w domu jest
#     więcej dzieci na tym komputerze - czas rodzeństwa. To NIE dotyczy
#     PIN-u, przypisania ról (rodzic/dziecko) ani danych Firebase - te
#     zostają w pełni zablokowane przez regułę wyżej (tylko odczyt).
#     Bardziej precyzyjne rozwiązanie (osobne uprawnienia per-SID przez
#     "CREATOR OWNER") jest możliwe, ale wymaga testów na żywym Windowsie
#     zanim trafi do produkcji - nie ryzykujemy tu "na ślepo".
# --------------------------------------------------------------
$ProfilesDir = Join-Path $AppDir "data\profiles"
New-Item -ItemType Directory -Force -Path $ProfilesDir | Out-Null

icacls "$ProfilesDir" /inheritance:r | Out-Null
icacls "$ProfilesDir" /grant:r "SYSTEM:(OI)(CI)F" | Out-Null
icacls "$ProfilesDir" /grant:r "*S-1-5-32-544:(OI)(CI)F" | Out-Null   # Administrators
icacls "$ProfilesDir" /grant:r "*S-1-5-32-545:(OI)(CI)M" | Out-Null   # Users: Modify (odczyt+zapis własnego licznika czasu)

Write-Host "[OK] Wyjatek zapisu ustawiony na: $ProfilesDir (potrzebne do zliczania czasu dziecka)."

# --------------------------------------------------------------
# 1c) config\ - PIN, przypisania ról (rodzic/dziecko), dane Firebase.
#     W odróżnieniu od reszty drzewa (gdzie standardowe konto dostaje
#     Read+Execute), TU standardowe konto (grupa "Users") nie dostaje
#     KOMPLETNIE NIC - ani odczytu, ani wykonania, ani nawet "traverse".
#     To dokładnie to, o co prosiliście: folder z blokadą readu.
#
#     Program NADAL musi umieć te dane odczytać/zapisać nawet na koncie
#     dziecka - robi to teraz za pośrednictwem broker_server.py (osobny
#     proces działający ZAWSZE jako SYSTEM, patrz sekcja "BROKER TASK"
#     niżej i broker_client.py/broker_server.py w kodzie źródłowym).
#     Żadne inne miejsce w kodzie nie powinno już otwierać plików z tego
#     folderu bezpośrednio dla konta bez uprawnień - jeśli w przyszłości
#     dodacie nowy plik ustawień w config\, pamiętajcie o przepuszczeniu
#     go przez broker_client.py tak samo jak istniejące trzy pliki.
# --------------------------------------------------------------
$ConfigDir = Join-Path $AppDir "config"
New-Item -ItemType Directory -Force -Path $ConfigDir | Out-Null

icacls "$ConfigDir" /inheritance:r | Out-Null
icacls "$ConfigDir" /grant:r "SYSTEM:(OI)(CI)F" | Out-Null
icacls "$ConfigDir" /grant:r "*S-1-5-32-544:(OI)(CI)F" | Out-Null   # Administrators
# CELOWO: zero wpisu dla "Users" tutaj.

Write-Host "[OK] $ConfigDir zablokowany calkowicie dla standardowych kont (0 dostepu - nawet bez odczytu)."

if ($PermissionsOnly) {
    Write-Host "`n-PermissionsOnly: pomijam rejestracje zadania w Harmonogramie Zadan."
    Write-Host "Done."
    exit 0
}

# --------------------------------------------------------------
# 2) SCHEDULED TASK
#    - Trigger: at ANY logon -> covers "starts every time the computer is
#      turned on" (in practice: on the next logon after boot).
#    - RunLevel Highest: if an admin account logs in (e.g. yours, the
#      parent's), the program automatically gets full privileges, with NO
#      UAC popup (Task Scheduler itself handles the elevation). If the
#      child's standard (non-admin) account logs in, it gets whatever that
#      account can have (i.e. normal, no admin) - Windows deliberately
#      does NOT allow any program to grant itself admin rights on an
#      account that doesn't have them (that's a real OS security boundary,
#      not something a script can bypass - and it works in your favor,
#      since it also protects against the child).
#    - Restart on failure: if the process gets killed (Task Manager / X),
#      Task Scheduler relaunches it automatically (up to 999 times, every
#      1 minute) - no custom "watchdog" needed.
# --------------------------------------------------------------
Write-Host "`nRegistering the scheduled task..."

# Usuń ewentualne stare zadania - i to pod NOWĄ nazwą (ponowne
# uruchomienie tego skryptu), i pod STARĄ nazwą używaną kiedyś przez
# autostart_setup.bat ("KontrolaRodzicielska"), żeby po aktualizacji nie
# zostały dwa konkurujące ze sobą zadania w Harmonogramie Zadań.
Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
Unregister-ScheduledTask -TaskName "KontrolaRodzicielska" -Confirm:$false -ErrorAction SilentlyContinue

if ($PythonwExe -ne "") {
    $Action = New-ScheduledTaskAction -Execute $PythonwExe -Argument '"main.py"' -WorkingDirectory $WorkDir
} else {
    $Action = New-ScheduledTaskAction -Execute $ExePath -WorkingDirectory $WorkDir
}
$Trigger = New-ScheduledTaskTrigger -AtLogOn
$Principal = New-ScheduledTaskPrincipal -GroupId "BUILTIN\Users" -RunLevel Highest
$Settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -RestartCount 999 `
    -RestartInterval (New-TimeSpan -Minutes 1) `
    -ExecutionTimeLimit (New-TimeSpan -Hours 0)   # 0 = no time limit on how long it can run

Register-ScheduledTask -TaskName $TaskName `
    -Action $Action -Trigger $Trigger -Principal $Principal -Settings $Settings `
    -Description "Jellyfish Parental Controls - autostart and auto-restart" `
    -Force | Out-Null

Write-Host "[OK] Task '$TaskName' registered (autostart at logon + auto-restart every 1 min, up to 999 times)."

# --------------------------------------------------------------
# 3) BROKER TASK - broker_server.py (patrz plik po pełne wyjaśnienie)
#    W ODRÓŻNIENIU od zadania powyżej:
#      - Trigger: AtStartup (przy STARCIE KOMPUTERA), nie AtLogOn - broker
#        musi działać NIEZALEŻNIE od tego, czy ktokolwiek jest zalogowany
#        (żeby był gotowy, zanim jeszcze dziecko się zaloguje).
#      - Principal: SYSTEM (nie "BUILTIN\Users") - to WŁAŚNIE ten proces
#        ma mieć pełny dostęp do config\, którego zwykłym kontom właśnie
#        odebraliśmy w kroku 1c.
#      - Brak okna: SYSTEM działa w sesji 0, więc i tak nic by nie bylo
#        widac - to bez znaczenia, bo broker nie pokazuje zadnego UI.
# --------------------------------------------------------------
Write-Host "`nRegistering the broker task (runs as SYSTEM, protects config\)..."

Unregister-ScheduledTask -TaskName $BrokerTaskName -Confirm:$false -ErrorAction SilentlyContinue

$BrokerExePath = Join-Path $WorkDir $BrokerExeName
$BrokerScript  = Join-Path $WorkDir "broker_server.py"

if ($PythonwExe -ne "") {
    if (Test-Path $BrokerScript) {
        $BrokerAction = New-ScheduledTaskAction -Execute $PythonwExe -Argument '"broker_server.py"' -WorkingDirectory $WorkDir
    } else {
        Write-Host "[OSTRZEZENIE] Nie znaleziono $BrokerScript - pomijam rejestracje zadania brokera."
        Write-Host "Konto dziecka NIE bedzie mialo dostepu do PIN-u/roli/Firebase, dopoki ten plik tam nie trafi."
        $BrokerAction = $null
    }
} elseif (Test-Path $BrokerExePath) {
    $BrokerAction = New-ScheduledTaskAction -Execute $BrokerExePath -WorkingDirectory $WorkDir
} else {
    Write-Host "[OSTRZEZENIE] Nie znaleziono $BrokerExePath - pomijam rejestracje zadania brokera."
    Write-Host "(Ten build .exe najwyrazniej nie zawiera jeszcze skompilowanego brokera - patrz 1_build_exe.bat.)"
    $BrokerAction = $null
}

if ($BrokerAction -ne $null) {
    $BrokerTrigger = New-ScheduledTaskTrigger -AtStartup
    $BrokerPrincipal = New-ScheduledTaskPrincipal -UserId "SYSTEM" -LogonType ServiceAccount -RunLevel Highest
    $BrokerSettings = New-ScheduledTaskSettingsSet `
        -AllowStartIfOnBatteries `
        -DontStopIfGoingOnBatteries `
        -StartWhenAvailable `
        -RestartCount 999 `
        -RestartInterval (New-TimeSpan -Minutes 1) `
        -ExecutionTimeLimit (New-TimeSpan -Hours 0)

    Register-ScheduledTask -TaskName $BrokerTaskName `
        -Action $BrokerAction -Trigger $BrokerTrigger -Principal $BrokerPrincipal -Settings $BrokerSettings `
        -Description "Jellyfish Parental Controls - broker (SYSTEM) chroniacy config\" `
        -Force | Out-Null

    # Startujemy go teraz, od razu - bez tego dzialalby dopiero po
    # najblizszym restarcie komputera, a chcemy, zeby ochrona dzialala
    # natychmiast po uruchomieniu tego skryptu.
    try {
        Start-ScheduledTask -TaskName $BrokerTaskName
        Write-Host "[OK] Task '$BrokerTaskName' registered and started now (runs as SYSTEM at every boot)."
    } catch {
        Write-Host "[OSTRZEZENIE] Zadanie zarejestrowane, ale nie udalo sie uruchomic go teraz: $_"
        Write-Host "Zadziala po najblizszym restarcie komputera."
    }
}

Write-Host "`nDone."
