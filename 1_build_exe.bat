@echo off
:: ============================================================
:: 1_build_exe.bat
:: Buduje JellyfishPC.exe z kodu Pythona (PyInstaller).
:: Uruchom to NA WINDOWSIE, w folderze z main.py i reszta plikow
:: aplikacji (ten skrypt spodziewa sie lezec obok main.py).
:: ============================================================
cd /d "%~dp0"
set "ROOT=%~dp0"

:: NAPRAWA "PermissionError: [WinError 5] Odmowa dostepu: ...build\...":
:: PyInstaller przy --clean probuje skasowac stary folder roboczy "build\"
:: - jesli projekt lezy w OneDrive (np. OneDrive\Pulpit), synchronizacja
:: chmurki potrafi trzymac te pliki i kasowanie pada z WinError 5. Czyscimy
:: "build\" JAWNIE przed kazdym buildem; clean_dirs.ps1 odsuwa do %TEMP%
:: pliki, ktorych nie da sie skasowac (np. uruchomiony .exe).
powershell -NoProfile -ExecutionPolicy Bypass -File "%ROOT%clean_dirs.ps1" build

echo Instaluje PyInstaller ^(jesli brakuje^)...
python -m pip install --upgrade pyinstaller --quiet

echo.
echo Buduje JellyfishPC.exe...
echo.

:: --name          nazwa exe (JellyfishPC.exe)
:: --windowed      bez czarnej konsoli w tle (to appka z GUI/tray)
:: --onedir        folder z exe + biblioteki OBOK niego (NIE --onefile:
::                 --onefile rozpakowuje sie za kazdym razem do TYMCZASOWEGO
::                 folderu, ktory znika po zamknieciu programu - a assets/
::                 musi PRZETRWAC miedzy uruchomieniami, bo tam wrzucasz
::                 wlasne logo/ikony/dzwieki)
:: UWAGA: CELOWO bez --uac-admin (nie wbudowujemy manifestu
:: "requireAdministrator" w sam exe). Program i tak jest odpalany przez
:: zadanie w Harmonogramie Zadan z ustawieniem "najwyzsze uprawnienia"
:: (RunLevel Highest) - to WYSTARCZY do automatycznej elewacji dla konta
:: administratora. Dodanie WLASNEGO manifestu w exe NA DODATEK do tego
:: powoduje konflikt dwoch mechanizmow elewacji i typowy blad
:: "740 - wymaga podniesienia uprawnien" przy starcie z Harmonogramu Zadan
:: (Harmonogram uruchamia procesy przez CreateProcess, a nie przez zwykle
:: klikniecie w Eksploratorze, wiec manifest exe wtedy przeszkadza, a nie
:: pomaga). Jesli chcesz recznie odpalic .exe z pelnymi uprawnieniami poza
:: Harmonogramem, kliknij prawym -> "Uruchom jako administrator".
:: --icon          podmien na wlasna ikonke .ico, jesli ja masz (opcjonalnie)
:: --add-data      dolacza folder assets (Windows: separator to ";")
:: --collect-all pygame: NAPRAWA "mp3 caly czas nie dzialaja" - PyInstaller
::                 polega na wlasnym hooku dla pygame, zeby spakowac razem z
::                 .exe biblioteki SDL2*.dll, na ktorych opiera sie
::                 pygame.mixer. Jesli ten hook akurat zawiedzie (np. inna
::                 wersja pyinstaller-hooks-contrib), `import pygame` w
::                 zbudowanym .exe od razu rzuca wyjatek (brak DLL) - program
::                 wtedy w ogole nie probuje odtworzyc mp3, tylko od razu
::                 leci do dzwieku zastepczego (beep). --collect-all wymusza
::                 zebranie WSZYSTKICH plikow pygame (kod + dane + DLL)
::                 jawnie, zamiast polegac wylacznie na automatycznym hooku.
python -m PyInstaller ^
  --name "JellyfishPC" ^
  --noconfirm ^
  --clean ^
  --hidden-import appwrite_local_oauth ^
  --hidden-import appwrite_http ^
  --hidden-import ipc_backend ^
  --hidden-import config_manager ^
  --hidden-import accounts_store ^
  --hidden-import windows_accounts ^
  --hidden-import appwrite_client ^
  --hidden-import lang ^
  --hidden-import paths ^
  --hidden-import broker_client ^
  --windowed ^
  --onedir ^
  --icon "assets\icons\icon.ico" ^
  --add-data "assets;assets" ^
  --hidden-import pystray._win32 ^
  --hidden-import PIL._tkinter_finder ^
  --hidden-import PIL.ImageTk ^
  --collect-all pygame ^
  main.py

if errorlevel 1 (
    echo.
    echo [BLAD] Budowanie nie powiodlo sie - sprawdz komunikaty powyzej.
    echo Jesli brakuje "assets\icons\icon.ico", usun linie --icon albo
    echo wrzuc tam wlasna ikonke.
    if /i not "%~1"=="/no-pause" pause
    exit /b 1
)

echo.
echo Buduje JellyfishPCBroker.exe ^(maly proces SYSTEM chroniacy config\^)...
echo.

:: Broker trzyma teraz sesje Appwrite (zaszyfrowana DPAPI) i wykonuje zapytania
:: do bazy za aplikacje, wiec wciaga takze moduly appwrite_* i secret_store
:: (wymienione nizej jako hidden-import - sa importowane w funkcjach).
:: Osobny .exe - broker_server.py nie potrzebuje pystray/Pillow/
:: pygame/mss (zaden GUI), wiec --onefile jest tu w porzadku (w
:: odroznieniu od glownej appki wyzej) - i tak nie trzyma zadnych wlasnych
:: plikow "na zewnatrz" siebie miedzy uruchomieniami. Bez --windowed:
:: konsola i tak nigdy nie bedzie widoczna (dziala w sesji 0 jako SYSTEM),
:: a zostawienie trybu konsolowego ulatwia reczne testowanie tego exe
:: przed wdrozeniem (zobaczysz Write/print na ekranie, jesli odpalisz go
:: samodzielnie z wiersza polecen administratora).
:: --hidden-import pywintypes/pythoncom/win32timezone: zabezpieczenie na
:: wypadek, gdyby automatyczne wykrywanie zaleznosci pywin32 przez
:: PyInstaller zawiodlo (typowy objaw: exe startuje i od razu pokazuje
:: "ModuleNotFoundError: No module named 'pywintypes'"). Jesli to sie
:: nadal zdarza mimo tych flag, sprawdz czy "pip install pywin32" trafil
:: NAPRAWDE do tego samego Pythona, ktorym jest uruchamiany ten .bat
:: (polecenie "where python" nie powinno pokazywac wiecej niz jednej
:: instalacji) - patrz tez PRZECZYTAJ.txt.
python -m PyInstaller ^
  --name "JellyfishPCBroker" ^
  --onefile ^
  --clean ^
  --hidden-import pywintypes ^
  --hidden-import pythoncom ^
  --hidden-import win32timezone ^
  --hidden-import win32security ^
  --hidden-import win32api ^
  --hidden-import win32con ^
  --hidden-import broker_core ^
  --hidden-import secret_store ^
  --hidden-import appwrite_direct ^
  --hidden-import appwrite_client ^
  --hidden-import appwrite_http ^
  --hidden-import appwrite_realtime ^
  --hidden-import appwrite_schema ^
  --hidden-import windows_accounts ^
  --hidden-import accounts_store ^
  broker_server.py

if errorlevel 1 (
    echo.
    echo [BLAD] Budowanie brokera nie powiodlo sie - sprawdz komunikaty
    echo powyzej. Glowna appka ^(JellyfishPC.exe^) zbudowala sie poprawnie,
    echo ale bez brokera konto dziecka nie bedzie mialo dostepu do
    echo PIN-u/roli/Appwrite po zablokowaniu config\ - napraw to przed
    echo wdrozeniem.
    if /i not "%~1"=="/no-pause" pause
    exit /b 1
)

:: Kopiujemy zbudowany broker OBOK glownej appki - installer.iss
:: spodziewa sie go w tym samym folderze co JellyfishPC.exe (patrz
:: sekcja [Files] w installer.iss).
copy /y "dist\JellyfishPCBroker.exe" "dist\JellyfishPC\JellyfishPCBroker.exe" >nul

echo.
echo Buduje JellyfishPCWatchdog.exe ^(SYSTEM, autostart+auto-restart^)...
echo.

:: Ten sam powod --onefile co przy brokerze: brak GUI, nie trzyma zadnych
:: wlasnych plikow "na zewnatrz" siebie miedzy uruchomieniami (assets/ nie
:: jest mu potrzebny - to JellyfishPC.exe, ktorego on uruchamia, korzysta
:: z assets/ obok SIEBIE, nie obok Watchdoga).
:: Hidden-importy: to samo zabezpieczenie na wypadek zawodnego
:: autowykrywania zaleznosci pywin32 przez PyInstaller co przy brokerze -
:: patrz komentarz przy budowaniu JellyfishPCBroker.exe wyzej.
python -m PyInstaller ^
  --name "JellyfishPCWatchdog" ^
  --onefile ^
  --clean ^
  --hidden-import pywintypes ^
  --hidden-import pythoncom ^
  --hidden-import win32timezone ^
  --hidden-import win32ts ^
  --hidden-import win32profile ^
  --hidden-import win32job ^
  --hidden-import win32pipe ^
  --hidden-import psutil ^
  watchdog_app.py

if errorlevel 1 (
    echo.
    echo [BLAD] Budowanie Watchdoga nie powiodlo sie - sprawdz komunikaty
    echo powyzej. JellyfishPC.exe i Broker zbudowaly sie poprawnie, ale bez
    echo Watchdoga NIE BEDZIE zadnego autostartu - napraw to przed wdrozeniem.
    if /i not "%~1"=="/no-pause" pause
    exit /b 1
)

:: Kopiujemy zbudowanego Watchdoga OBOK glownej appki - installer.iss
:: rejestruje go jako zadanie w Harmonogramie Zadan bezposrednio z tego
:: folderu (patrz sekcja [Files]/CurStepChanged w installer.iss).
copy /y "dist\JellyfishPCWatchdog.exe" "dist\JellyfishPC\JellyfishPCWatchdog.exe" >nul

:: --- UI Electron (panel rodzica + ekran blokady) ----------------------
:: PyInstaller pakuje TYLKO Pythona. Bez tego kroku zainstalowana aplikacja
:: nie ma Electrona, `electron_lock.is_available()` zwraca False i caly
:: interfejs leci fallbackiem do Tkintera (wyglada jak "czysty Python").
:: Kopiujemy kod UI + runtime Electrona (electron.exe) bez node_modules.
echo.
echo Kopiuje UI Electron do dist\JellyfishPC\electron...
if exist "electron\main.js" (
  robocopy "electron" "dist\JellyfishPC\electron" /E /XD node_modules __pycache__ .git /NFL /NDL /NJH /NJS /NP >nul
  if exist "electron\node_modules\electron\dist\electron.exe" (
    robocopy "electron\node_modules\electron\dist" "dist\JellyfishPC\electron\runtime" /E /NFL /NDL /NJH /NJS /NP >nul
  ) else (
    echo [UWAGA] Brak electron\node_modules\electron\dist - uruchom "npm install" w folderze electron.
  )
) else (
  echo [UWAGA] Brak folderu electron - panel i ekran blokady uzyja Tkintera.
)

:: WAZNE: start.bat to zwykly plik tekstowy, PyInstaller o nim nie wie i
:: nigdy go nie skopiuje sam. Watchdog GO JUZ NIE UZYWA (odpala
:: JellyfishPC.exe bezposrednio, patrz watchdog_app.py:
:: _resolve_launch_target) - zostaje tu tylko jako wygodny reczny/
:: deweloperski sposob odpalenia aplikacji bez Watchdoga.
copy /y "start.bat" "dist\JellyfishPC\start.bat" >nul

echo.
echo ============================================================
echo  Gotowe! Zbudowane programy sa w:
echo  dist\JellyfishPC\JellyfishPC.exe
echo  dist\JellyfishPC\JellyfishPCBroker.exe
echo  dist\JellyfishPC\JellyfishPCWatchdog.exe
echo  ^(razem z folderem assets obok nich^)
echo.
echo  Ten CALY folder dist\JellyfishPC\ jest tym, co bedzie
if /i not "%~1"=="/no-pause" echo  instalowane - uruchom teraz 2_build_setup.bat ^(nowy instalator^).
echo ============================================================
if /i not "%~1"=="/no-pause" pause
exit /b 0
