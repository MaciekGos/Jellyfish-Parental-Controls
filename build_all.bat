@echo off
setlocal
cd /d "%~dp0"
set "ROOT=%~dp0"

echo.
echo Usuwam poprzednie foldery dist i build...
:: Uwaga: jesli w dist\ lezy URUCHOMIONY JellyfishSetup-Windowsx64.exe
:: (albo JellyfishPC.exe), Windows blokuje kasowanie pliku. clean_dirs.ps1
:: odsuwa takie pliki do %TEMP% i dzieki temu build nie wywala sie na
:: starcie komunikatem "Odmowa dostepu".
powershell -NoProfile -ExecutionPolicy Bypass -File "%ROOT%clean_dirs.ps1" dist build

echo.
echo [1/2] Buduje aplikacje, brokera i watchdog...
call "%ROOT%1_build_exe.bat" /no-pause
if errorlevel 1 goto :build_failed

echo.
echo [2/2] Buduje deinstalator i instalator...
call "%ROOT%2_build_setup.bat" /no-pause
if errorlevel 1 goto :build_failed

echo.
echo ============================================================
echo  Gotowe! Instalator: dist\JellyfishSetup-Windowsx64.exe
echo ============================================================
if /i "%~1"=="/pause" pause
exit /b 0

:build_failed
echo.
echo [BLAD] Jeden z etapow budowania zakonczyl sie niepowodzeniem.

:fail
if /i "%~1"=="/pause" pause
exit /b 1
