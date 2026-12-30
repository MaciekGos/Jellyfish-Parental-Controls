@echo off
:: ============================================================
:: 2_build_setup.bat
:: Buduje NOWY, wlasny instalator: JellyfishSetup-Windowsx64.exe (animowany kreator
:: z ikonami Phosphor) + deinstalator unins000.exe.
::
:: Zastepuje Inno Setup (stary installer.iss lezy w legacy\ na wszelki
:: wypadek). Uruchom NA WINDOWSIE (64-bit Python), PO 1_build_exe.bat.
:: ============================================================
cd /d "%~dp0"
set "ROOT=%~dp0"
if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"

if not exist "dist\JellyfishPC\JellyfishPC.exe" (
    echo [BLAD] Brak dist\JellyfishPC\JellyfishPC.exe - najpierw uruchom 1_build_exe.bat
    if /i not "%~1"=="/no-pause" pause
    exit /b 1
)

python -m pip install --upgrade pyinstaller pillow --quiet

:: Czyscimy folder roboczy przez clean_dirs.ps1 - odsuwa zablokowane pliki
:: (np. uruchomiony instalator) do %TEMP% zamiast wywalac build.
powershell -NoProfile -ExecutionPolicy Bypass -File "%ROOT%\clean_dirs.ps1" build_setup

echo.
echo [0/3] Generuje obraz okna startowego instalatora...
echo.
python "%ROOT%\installer\make_splash.py"
if errorlevel 1 goto :fail

echo.
echo [1/3] Buduje deinstalator ^(unins000.exe^)...
echo.
:: --uac-admin: instalator/deinstalator ZAWSZE prosi o uprawnienia
:: administratora (inaczej nie zapisze do Program Files ani nie zarejestruje
:: zadan Harmonogramu). To dotyczy TYLKO tych dwoch exe - glowna aplikacja
:: nadal jest budowana bez --uac-admin (patrz komentarz w 1_build_exe.bat).
python -m PyInstaller ^
  --name unins000 --onefile --windowed --uac-admin --noconfirm --clean ^
  --workpath build_setup\unins --specpath build_setup ^
  --icon "%ROOT%\assets\icons\icon.ico" ^
  --paths "%ROOT%" --paths "%ROOT%\installer" ^
  --add-data "%ROOT%\assets\fonts;assets\fonts" ^
  --add-data "%ROOT%\assets\logo.png;assets" ^
  --add-data "%ROOT%\assets\icons\icon.ico;assets\icons" ^
  "%ROOT%\installer\setup_app.py"
if errorlevel 1 goto :fail

echo Podpisuje deinstalator...
powershell -NoProfile -ExecutionPolicy Bypass -File "%ROOT%\installer\sign_release.ps1" -FilePath "%ROOT%\dist\unins000.exe"
if errorlevel 1 goto :fail

copy /y "dist\unins000.exe" "dist\JellyfishPC\unins000.exe" >nul

echo Podpisuje pliki wykonywalne aplikacji przed utworzeniem payload.zip...
powershell -NoProfile -ExecutionPolicy Bypass -File "%ROOT%\installer\sign_release.ps1" -Directory "%ROOT%\dist\JellyfishPC"
if errorlevel 1 goto :fail

echo.
echo [2/3] Pakuje pliki programu do payload.zip ^(i liczy SHA-256^)...
echo.
python installer\make_payload.py "dist\JellyfishPC" "payload.zip"
if errorlevel 1 goto :fail

echo.
echo [3/3] Buduje JellyfishSetup-Windowsx64.exe...
echo.
:: Budowa z wlasnego specu (JellyfishSetup.spec) zamiast CLI - spec dodaje
:: okno startowe (--splash) z animowanym paskiem postepu oraz manifest UAC.
python -m PyInstaller ^
  --noconfirm --clean ^
  --distpath "%ROOT%\dist" ^
  --workpath "%ROOT%\build_setup\setup" ^
  "%ROOT%\JellyfishSetup.spec"
if errorlevel 1 goto :fail

echo Podpisuje pozostale pliki wykonywalne w dist...
powershell -NoProfile -ExecutionPolicy Bypass -File "%ROOT%\installer\sign_release.ps1" -Directory "%ROOT%\dist"
if errorlevel 1 goto :fail

echo.
echo ============================================================
echo  Gotowe!  dist\JellyfishSetup-Windowsx64.exe  - to jest Twoj instalator
echo  ^(jeden plik, payload.zip jest w srodku^).
echo  Cichy tryb:  JellyfishSetup-Windowsx64.exe --silent
echo  Podglad bez instalowania ^(tryb testowy^):
echo      python installer\setup_app.py --demo
echo ============================================================
if /i not "%~1"=="/no-pause" pause
exit /b 0

:fail
echo.
echo [BLAD] Budowanie instalatora nie powiodlo sie - sprawdz komunikaty powyzej.
if /i not "%~1"=="/no-pause" pause
exit /b 1
