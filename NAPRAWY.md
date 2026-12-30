# NAPRAWY (2026-10-25) - pliki .bat i assets w .exe

- Wszystkie .bat mialy konce linii LF (sam \n) zamiast CRLF. cmd.exe z takimi plikami
  gubi etykiety (goto :fail / :found_python) i potrafi zle parsowac bloki ( ... ) oraz ^.
  Teraz: CRLF + sam ASCII (polskie znaki w komentarzach usuniete). .ps1: UTF-8 z BOM + CRLF.
- install.bat: `set PYTHON_EXE=%%i & goto` zapisywal sciezke ze spacja na koncu; teraz
  `set "PYTHON_EXE=%%i"`. Pomijana jest atrapa Pythona z Microsoft Store (WindowsApps).
  Pip i test importow uzywaja TEGO SAMEGO pythona. `set DATA_DIR=` bez cudzyslowow w wartosci.
  Sciezka z nawiasami nie jest juz wypisywana wewnatrz bloku if (...).
- setup_watchdog.bat: ta sama selekcja pythona; z APP_DIR obcinany koncowy `\`.
- 2_build_setup.bat: sciezki bezwzgledne (%ROOT%) - przy --specpath PyInstaller liczy
  wzgledne sciezki --add-data/--icon od folderu .spec, nie od biezacego.
- paths.py: PyInstaller >= 6 (onedir) wrzuca assets do _internal\ (sys._MEIPASS), a aplikacja
  szukala ich obok .exe -> brak czcionek ikon, logo i dzwiekow. Przy starcie brakujace pliki
  sa dokopiowywane z paczki do assets\ (istniejacych nie nadpisuje).

# ZMIANY (2026-10-24)

## Ikony: emoji -> Phosphor Icons
- Nowy modul `icons.py` + czcionki w `assets/fonts/` (Phosphor regular/bold/fill,
  mapa nazw `phosphor_map.json`). Ikony rysowane przez Pillow, dowolny kolor.
- `branding.py`: klucze ikon mapuja sie na ikony Phosphor; wlasny plik
  `assets/icons/<klucz>.png` nadal ma pierwszenstwo.
- Usuniete emoji z: tray_app, onboarding, lock_overlay, pause_overlay,
  countdown_window, overlay (toasty), timer_engine, appwrite_wizard (spinner to
  teraz obracajaca sie ikona), lang.py oraz strony OAuth (SVG Phosphor).
- Pole PIN nadal uzywa znaku maskujacego (to nie ikona).

## Bledy
- lang.py: zdublowany klucz `child_unlock`.
- Przycisk "Zablokuj teraz" mial ikone podwojnie (emoji w tekscie + icon_key).
- Etykiety bledow z ikona nie "czyscily" ikony po `config(text="")`.

## Nowy instalator (zamiast Inno Setup)
- `installer/` - animowany kreator (tkinter + Pillow), PL/EN wg jezyka Windows.
- Buduj wszystko jednym skryptem: `build_all.bat` (czyści `dist\` i `build\`) -> `dist\JellyfishSetup-Windowsx64.exe`.
- Ta sama logika co dawny .iss (kill procesow, takeown/icacls/rmdir, 2 zadania
  Harmonogramu, start Watchdoga, pelna deinstalacja z Logs).
- Deinstalator `unins000.exe` + wpis w "Aplikacje i funkcje"; stary wpis Inno
  jest usuwany przy aktualizacji.
- Tryby: `--silent`, podglad bez instalowania: `python installer\setup_app.py --demo`.
- Stary instalator: `legacy/installer_inno_classic.iss`.

# NAPRAWY (2026-10-15)

## 1. Aplikacja znika po instalacji (ikona miga w zasobniku, UI sie nie pokazuje)
Objaw: proces umiera PO STWORZENIU ikony pystray, po cichu, bez okienka bledu.

Co zmieniono:
- **main.py** - wlaczony `faulthandler` z zapisem zrzutu WSZYSTKICH watkow
  do `app_debug.log`. Gdy proces ginie NATYWNIE (access violation w
  SDL2/pygame/tk/DLL), zwykly try/except w main() w ogole sie nie
  wykonuje - faulthandler zlapie taki zgon i zapisze stosy watkow.
  PO NASTEPNEJ AWARII OTWORZ:
  `C:\Program Files\Jellyfish Parental Controls Logs\app_debug.log`
  (albo `app_debug.log` obok .exe) - zobaczysz KTO zabil proces.
- **main.py** - gdy petla `tray.run()` zakonczy sie sama z siebie,
  zostawia wpis w logu i konczy proces kodem 2 (Watchdog ja wskrzesi,
  zamiast traktowac zgon jako czyste zamkniecie).
- **tray_app.py** - wyjatek z pętli komunikatow pystray jest logowany
  (`tray_icon_loop_crash`) i przekazywany dalej zamiast zabijac proces
  bez sladu.

Jak zdiagnozowac po rebuildzie:
1. Zainstaluj, odczekaj do "znikniecia".
2. Otworz `C:\Program Files\Jellyfish Parental Controls Logs\app_debug.log`.
   - Jest tam zrzut watkow z faulthandlera = crash natywny (najczesciej
     pygame/SDL2 przy mixer.init na tokenie SYSTEM bez urzadzenia audio,
     albo tk/DLL). Podeślij mi ten zrzut.
   - Jest tam `tray_icon_loop_crash` z tracebackiem = wiadomo dokladnie
     co rzucilo.
   - Jest tam `tray_run_returned_unexpectedly` = backend pystray stracil
     okno komunikatow.

## 2. installer.iss - logo prosto z assets\ (bez kopiowania do dist)
- `Source: "dist\JellyfishPC\assets\logo.png"; Flags: dontcopy`
  zastapione `Source: "assets\logo.png"; Flags: dontcopy`.
- Mozesz teraz podmienic logo i przekompilowac SAM instalator (F9 w Inno)
  bez budowania .exe i bez zadnego kopiowania.

## 3. 1_build_exe.bat - PermissionError [WinError 5] przy budowaniu Watchdoga
- Folder `build\` jest czyszczony JAWNIE przed kazdym buildem.
- Jesli kasowanie nie wyjdzie (OneDrive trzyma pliki), skrypt konczy sie
  ZROZUMIALYM komunikatem zamiast tracebackiem z shutil.
- TRWALE ROZWIAZANIE: przenies projekt z `OneDrive\Pulpit` np. do
  `C:\dev\jfix` - OneDrive regularnie blokuje build.
- Usun recznie raz resztki: foldery `build`, `dist`, `__pycache__` oraz
  pliki `JellyfishPC*.spec` - po przenosinach zaczniesz od czysta.
