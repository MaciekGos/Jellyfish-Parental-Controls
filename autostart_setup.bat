@echo off
:: ============================================================
:: autostart_setup.bat
:: Zostaje pod ta sama nazwa (dla kompatybilnosci z README/starymi
:: instrukcjami), ale caly rzeczywisty autostart robi teraz
:: JellyfishWatchdog (patrz watchdog_app.py) - jedno zadanie SYSTEM
:: zamiast dawnych dwoch (osobno "JellyfishPC" per-konto +
:: "JellyfishPCBroker"). Ten plik tylko przekazuje do
:: setup_watchdog.bat, ktory:
::   1) wymaga gotowego pliku JellyfishPCWatchdog.exe w Program Files
::      i zabezpiecza pliki przed rejestracja zadania SYSTEM,
::   2) rejestruje jedno zadanie "JellyfishPCWatchdog" (SYSTEM,
::      start komputera), ktore samo uruchamia JellyfishPC w kazdej
::      aktywnej sesji (rodzica i kazdego dziecka) - patrz
::      watchdog_app.py po pelne wyjasnienie.
::
:: Stara logika (icacls przez 2_protect_and_schedule.ps1,
:: dwa osobne zadania) zostaje w repo jako fallback/referencja, ale nie
:: jest juz domyslnie uzywana.
:: ============================================================

call "%~dp0setup_watchdog.bat"
