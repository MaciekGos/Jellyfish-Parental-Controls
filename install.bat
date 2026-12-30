@echo off
title Instalacja - KontrolaRodzicielska
color 0A
echo ============================================
echo  Instalacja KontrolaRodzicielska
echo ============================================
echo.

:: WAZNE: instalator musi dzialac jako Administrator, zeby pakiety trafily
:: do WSPOLNEJ (globalnej) instalacji Pythona, widocznej dla WSZYSTKICH
:: kont Windows na tym komputerze (rodzic + kazde dziecko + konto SYSTEM,
:: pod ktorym dziala zadanie autostartu). Zwykle "pip install" bez admina
:: instaluje pakiety TYLKO do profilu biezacego uzytkownika - wtedy inne
:: konta (w tym SYSTEM) nie widza pystray/Pillow/itd. i aplikacja u nich
:: w ogole sie nie uruchamia (blad "nie znaleziono pystray").
net session >nul 2>&1
if errorlevel 1 (
    echo Ten instalator wymaga uprawnien administratora
    echo ^(pakiety musza byc widoczne dla WSZYSTKICH kont na komputerze^).
    echo Uruchamiam ponownie jako Administrator...
    powershell -Command "Start-Process '%~f0' -Verb RunAs"
    exit /b
)

cd /d "%~dp0"

:: Sprawdz Python
python --version >nul 2>&1
if errorlevel 1 (
    echo [BLAD] Python nie jest zainstalowany albo nie ma go w PATH!
    echo Pobierz Python 3.11+ z https://python.org
    echo Podczas instalacji zaznacz:
    echo   - "Add Python to PATH"
    echo   - "Install for all users" ^(kluczowe - inaczej inne konta
    echo      Windows, w tym dzieci, nie beda widziec zainstalowanych
    echo      pakietow^)
    pause
    exit /b 1
)

:: Pierwszy python z PATH, z pominieciem atrapy Microsoft Store (WindowsApps) -
:: ta nie dziala dla konta SYSTEM ani dla innych uzytkownikow.
set "PYTHON_EXE="
for /f "delims=" %%i in ('where python 2^>nul') do (
    echo %%i| find /i "WindowsApps" >nul
    if errorlevel 1 if not defined PYTHON_EXE set "PYTHON_EXE=%%i"
)
if not defined PYTHON_EXE (
    echo [BLAD] Nie znaleziono prawdziwego Pythona ^(tylko atrapa Microsoft Store^).
    echo Zainstaluj Python z https://python.org ^(opcja "Install for all users"^).
    pause
    exit /b 1
)
echo [OK] Python znaleziony: %PYTHON_EXE%
echo.
echo Instalowanie pakietow globalnie ^(dla wszystkich kont^)...
echo.

:: "python -m pip" (zamiast samego "pip") gwarantuje, ze pakiety trafiaja
:: do TEGO SAMEGO Pythona, ktory potem uruchamia main.py - unika typowego
:: problemu, gdy "pip" w PATH wskazuje na inna instalacje Pythona niz
:: "python". Bez --user, wiec instalacja jest globalna (widoczna dla
:: wszystkich kont), pod warunkiem uruchomienia jako Administrator (patrz
:: wyzej) i Pythona zainstalowanego z opcja "Install for all users".
"%PYTHON_EXE%" -m pip install --upgrade pip --quiet
"%PYTHON_EXE%" -m pip install --upgrade -r requirements.txt --quiet

if errorlevel 1 (
    echo [BLAD] Instalacja pakietow nieudana!
    echo Sprobuj recznie ^(w wierszu polecen uruchomionym jako Administrator^):
    echo   python -m pip install --upgrade pystray Pillow psutil pygame mss pywin32
    pause
    exit /b 1
)

:: Zweryfikuj, ze pakiety faktycznie da sie zaimportowac - zeby nie
:: pokazywac "instalacja zakonczona", gdy w rzeczywistosci czegos brakuje.
"%PYTHON_EXE%" -c "import pystray, PIL, psutil, pygame, mss, win32pipe, win32file, win32ts, win32profile, win32security, ntsecuritycon" >nul 2>&1
if errorlevel 1 (
    echo [BLAD] Pakiety zostaly "zainstalowane", ale nie da sie ich
    echo zaimportowac w Pythonie znalezionym powyzej
    echo Sprawdz, czy nie masz kilku roznych instalacji Pythona w PATH
    echo ^(np. z Microsoft Store i z python.org jednoczesnie^) - moga
    echo kolidowac ze soba.
    pause
    exit /b 1
)

echo.
echo [OK] Wszystkie pakiety zainstalowane i widoczne globalnie!
echo.

:: Utworz staly folder danych aplikacji (config/assets/logs) w Program Files.
:: Wymaga uprawnien administratora - jesli sie nie uda, aplikacja i tak
:: sama utworzy go przy pierwszym uruchomieniu (start.bat prosi o admina).
set "DATA_DIR=C:\Program Files\Jellyfish Parental Controls"
if not exist "%DATA_DIR%" mkdir "%DATA_DIR%" >nul 2>&1
if not exist "%DATA_DIR%\config" mkdir "%DATA_DIR%\config" >nul 2>&1
if not exist "%DATA_DIR%\assets" mkdir "%DATA_DIR%\assets" >nul 2>&1
if not exist "%DATA_DIR%\logs" mkdir "%DATA_DIR%\logs" >nul 2>&1
if not exist "%DATA_DIR%\data" mkdir "%DATA_DIR%\data" >nul 2>&1

:: Jesli w folderze aplikacji sa juz jakies dzwieki/logo z poprzedniej wersji,
:: przenies je do nowej, stalej lokalizacji danych.
if exist "assets\logo.png" copy /y "assets\logo.png" "%DATA_DIR%\assets\" >nul 2>&1
if exist "assets\icon.ico" copy /y "assets\icon.ico" "%DATA_DIR%\assets\" >nul 2>&1
if exist "assets\dzwonek.mp3" copy /y "assets\dzwonek.mp3" "%DATA_DIR%\assets\" >nul 2>&1
if exist "assets\warn.mp3" copy /y "assets\warn.mp3" "%DATA_DIR%\assets\" >nul 2>&1

:: Zablokuj zwyklym (nie-administracyjnym) kontom - czyli kontu dziecka -
:: mozliwosc przegladania tego folderu w Eksploratorze ORAZ jakikolwiek
:: dostep (nawet odczyt) do podfolderu config\ (PIN, przypisanie rol,
:: dane Appwrite) - to ta sama logika (icacls), ktorej uzywa pelny
:: instalator .exe, patrz 2_protect_and_schedule.ps1 po
:: pelne wyjasnienie. Zeby aplikacja mimo to dzialala poprawnie na
:: koncie dziecka, ten sam krok uruchamia (i rejestruje na przyszle
:: restarty) broker_server.py - maly proces dzialajacy jako SYSTEM,
:: ktory w imieniu aplikacji czyta/zapisuje te pliki (patrz
:: broker_client.py/broker_server.py w kodzie).
echo Zabezpieczanie folderu danych ^(uprawnienia^)...
if exist "%~dp0folder_protect.py" (
    "%PYTHON_EXE%" "%~dp0folder_protect.py"
    if errorlevel 1 (
        echo [OSTRZEZENIE] Nie udalo sie ustawic uprawnien folderu danych.
        echo Aplikacja nadal bedzie dzialac, ale zwykle konto ^(dziecko^)
        echo bedzie moglo przegladac/zmieniac pliki w %DATA_DIR%.
    ) else (
        echo [OK] Folder danych zabezpieczony - zwykle konta ^(w tym
        echo rodzica, jesli nie jest adminem^) nie maja tam JUZ ZADNEGO
        echo dostepu - tylko SYSTEM i Administratorzy.
    )
) else (
    echo [OSTRZEZENIE] Nie znaleziono folder_protect.py - pomijam
    echo zabezpieczanie folderu.
)
echo.
echo Uruchom teraz autostart_setup.bat - zarejestruje JellyfishWatchdog
echo ^(SYSTEM^), ktory bedzie automatycznie uruchamial JellyfishPC w kazdej
echo sesji ^(rodzica i kazdego dziecka^) po kazdym starcie komputera.

echo.
echo ============================================
echo  Instalacja zakonczona!
echo.
echo  Dane aplikacji ^(config/assets/logi^) beda
echo  przechowywane w:
echo  %DATA_DIR%
echo.
echo  Uruchom aplikacje przez: start.bat
echo  ^(jako Administrator^)
echo.
echo  Aby program uruchamial sie automatycznie
echo  po zalogowaniu ^(autostart^), uruchom teraz:
echo  autostart_setup.bat
echo ============================================
echo.
pause
