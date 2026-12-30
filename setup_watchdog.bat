@echo off
:: ============================================================
:: setup_watchdog.bat
:: Zastepuje RAZEM stary autostart_setup.bat + 2_protect_and_schedule.ps1
:: (dwa zadania w Harmonogramie Zadan: "JellyfishPC" + "JellyfishPCBroker")
:: JEDNYM zadaniem: "JellyfishPCWatchdog" (SYSTEM, uruchamiane przy starcie
:: komputera) - patrz watchdog_app.py po pelne wyjasnienie, dlaczego to
:: wystarczy (Watchdog sam uruchamia JellyfishPC w kazdej aktywnej sesji).
::
:: Celowo BEZ PowerShella/osobnego .ps1 - samo rejestrowanie zadania robi
:: to bezposrednio przez schtasks.exe (wbudowane w Windows), a ustawianie
:: uprawnien folderu robi folder_protect.py (natywny Python, patrz ten
:: plik) - jeden mniej ruchomy element.
::
:: Uruchom jako Administrator, PO install.bat.
:: ============================================================

net session >nul 2>&1
if errorlevel 1 (
    powershell -Command "Start-Process '%~f0' -Verb RunAs"
    exit /b
)

:: Zadanie SYSTEM wskazuje wyłącznie na plik z chronionej lokalizacji
:: instalatora. Nigdy nie uruchamiaj kodu z katalogu, z którego wywołano
:: ten skrypt - może być zapisywalny przez zwykłe konto Windows.
set "APP_DIR=C:\Program Files\Jellyfish Parental Controls"
set "WATCHDOG_EXE=%APP_DIR%\JellyfishPCWatchdog.exe"
set "TASK_NAME=JellyfishPCWatchdog"

echo Folder z kodem:  %APP_DIR%
echo.

if not exist "%WATCHDOG_EXE%" (
    echo [BLAD] Nie znaleziono zainstalowanego Watchdoga:
    echo %WATCHDOG_EXE%
    echo Zainstaluj JellyfishSetup-Windowsx64.exe do Program Files przed konfiguracja autostartu.
    pause
    exit /b 1
)

:: ------------------------------------------------------------
:: 1) Usun stare jawne uprawnienia, a potem zostaw dostep tylko SYSTEM i
::    Administratorom. Przerwij, jesli oba kroki nie zakoncza sie poprawnie.
:: ------------------------------------------------------------
echo Zabezpieczam pliki instalacji przed zapisem przez zwykle konta...
icacls "%APP_DIR%" /reset /T /C >nul
if errorlevel 1 (
    echo [BLAD] Nie udalo sie zresetowac uprawnien plikow instalacji.
    echo Zadanie SYSTEM nie zostalo zarejestrowane.
    pause
    exit /b 1
)
:: Ogranicz tylko katalog glowny; ACE (OI)(CI) dziedzicza SYSTEM/Admini
:: przez pliki potomne. /T razem z /inheritance:r usuwa dziedziczenie z
:: kazdego pliku i moze zostawic Watchdoga bez prawa uruchomienia.
icacls "%APP_DIR%" /inheritance:r /grant:r "*S-1-5-18:(OI)(CI)F" "*S-1-5-32-544:(OI)(CI)F" >nul
if errorlevel 1 (
    echo [BLAD] Nie udalo sie ograniczyc dostepu do plikow instalacji.
    echo Zadanie SYSTEM nie zostalo zarejestrowane.
    pause
    exit /b 1
)
echo [OK] Pliki instalacji sa dostepne tylko dla SYSTEM i Administratorow.
echo.

:: ------------------------------------------------------------
:: 2) Zarejestruj/nadpisz JEDNO zadanie SYSTEM, trigger AtStartup,
::    RunLevel Highest, restart po awarii - bezposrednio przez schtasks,
::    bez posredniego pliku .xml/.ps1.
:: ------------------------------------------------------------
echo Rejestruje zadanie "%TASK_NAME%" w Harmonogramie Zadan...

schtasks /delete /tn "%TASK_NAME%" /f >nul 2>&1
:: Usun tez stare zadania sprzed tej zmiany, zeby nie zostaly dwa
:: konkurujace ze soba procesy.
schtasks /delete /tn "JellyfishPC" /f >nul 2>&1
schtasks /delete /tn "JellyfishPCBroker" /f >nul 2>&1
schtasks /delete /tn "KontrolaRodzicielska" /f >nul 2>&1

schtasks /create /tn "%TASK_NAME%" ^
    /tr "\"%WATCHDOG_EXE%\"" ^
    /sc onstart /ru SYSTEM /rl HIGHEST /f
if errorlevel 1 (
    echo [BLAD] Rejestracja zadania nie powiodla sie.
    pause
    exit /b 1
)

:: UWAGA: schtasks.exe (w odroznieniu od PowerShell New-ScheduledTaskSettingsSet
:: -RestartCount/-RestartInterval, ktorego uzywal stary 2_protect_and_schedule.ps1)
:: nie ma prostej, pewnej flagi "restartuj zadanie X razy po awarii". Nie jest
:: to tu potrzebne: watchdog_app.py to proces DLUGO DZIALAJACY z wlasna petla
:: "while True" (patrz ten plik) - AtStartup uruchamia go raz, a on sam pilnuje
:: JellyfishPC w kazdej sesji co kilka sekund. Jedyny scenariusz, w ktorym
:: przydalby sie restart NA POZIOMIE Harmonogramu Zadan, to gdyby padl SAM
:: Watchdog (nieobsluzony wyjatek poza glowna petla) - to bardzo rzadki
:: przypadek; jesli w praktyce sie zdarza, dodaj restart recznie w
:: Harmonogramie Zadan (Wlasciwosci zadania -> Ustawienia -> "Uruchom ponownie
:: co ... po nieudanej probie") albo przez PowerShell.

echo [OK] Zadanie "%TASK_NAME%" zarejestrowane ^(SYSTEM, start komputera^).
echo.

:: ------------------------------------------------------------
:: 3) Uruchom Watchdoga TERAZ, zeby nie czekac na restart.
:: ------------------------------------------------------------
schtasks /run /tn "%TASK_NAME%"
echo [OK] Watchdog uruchomiony.
echo.

echo ============================================
echo  Gotowe!
echo.
echo  JellyfishWatchdog dziala teraz jako SYSTEM i
echo  bedzie automatycznie uruchamial JellyfishPC
echo  w kazdej aktywnej sesji ^(rodzica i dziecka^),
echo  przy kazdym starcie komputera.
echo.
echo  Aby usunac:
echo  schtasks /delete /tn "%TASK_NAME%" /f
echo ============================================
echo.
pause
