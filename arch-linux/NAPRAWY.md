# NAPRAWY (2026-12-15, cd. 3) - bezpieczeństwo konta dziecka bez sudo (Linux)

Celem było zamknięcie dziur, w których dziecko (konto bez sudo, ale z własnym
procesem w sesji) mogło oszukać kontrolę czasu, PIN, watchdog albo blokadę
ekranu. Windows (pygame/winmm/winsound, DPAPI, broker) działa 1:1 bez zmian.

- **Profil czasu i sekrety przeniesione do roota** (`broker_core.py`,
  `linux_broker.py`, `broker_client.py`, `config_manager.py`, `paths.py`,
  `appwrite_direct.py`, `appwrite_client.py`, `startup.py`). Profil leży w
  `/var/lib/jellyfishpc/profiles/<sid>.json` (0600 root), a wspólne pliki
  (`global_settings.json` z hashem PIN-u, `accounts.json`, `firebase.json`)
  w `/var/lib/jellyfishpc/config/` (0600 root, katalog 0700). Gdy
  `/var/lib/jellyfishpc` istnieje, `paths.USES_SHARED_CONFIG=True` i zmienne
  `JELLYFISHPC_*` nie mają wpływu na wybór ścieżek. Broker przy starcie
  migruje dane z HOME zaufanego konta i **usuwa stare kopie z HOME** (także
  wtedy, gdy plik docelowy już istnieje) - dziecko nie może już edytować
  `today_remaining_minutes`, `weekly_limits`, `schedule`, `active=false` ani
  skasować profilu, żeby dostać 120 min. Odczyt `global_settings` przez
  brokera redaguje `pin_hash`, a `firebase` nie wydaje sekretów sesji.
- **Serwerowe liczenie czasu i uprawnienia w brokerze** (`broker_core.py`).
  Operacje `profile_read`/`profile_mutate`/`profile_tick`/`profile_apply_cloud`
  (plus `kiosk_lock`/`kiosk_restore`): `profile_tick` może tylko zmniejszać
  pozostały czas (ujemne sekundy ignorowane), `add_minutes`,
  `set_weekly_limits`, `set_daily_limit`, `set_field`, `set_countdown(True)`
  wymagają konta zaufanego administratora albo poprawnego PIN-u. Dziecku
  zostaje jedynie `remove_minutes`, `zero_remaining`, `set_countdown(False)`.
  `profile_mutate` z cudzym `sid` bez uprawnień → `forbidden`. Komendy z
  chmury (`profile_apply_cloud`) broker pobiera sam w trybie direct roota i
  zeruje wykonane pola (szereguje je `Broker._cloud_lock`). Heartbeat dla
  watchdoga zapisuje broker na podstawie PID-u z jądra (`SO_PEERCRED`,
  `Caller.pid`), a nie z treści żądania - dziecka nie da się „podszyć” pod
  inny PID.
- **PIN w panelu i `control_ipc`** (`ipc_backend.py`, `startup.py`,
  `control_ipc.py`). Gniazdo `/run/user/<uid>/jellyfishpc-control-<uid>.sock`
  ma 0600, ale i tak wymaga PIN-u: `add_minutes`, `remove_minutes`,
  `lock_now` w głównej aplikacji sprawdzają `_require_control_pin`
  (`shared_settings.verify_pin_result`). W `ipc_backend.dispatch` każda
  mutacja z `_MUTATING_METHODS` (poza krokami kreatora przed ukończeniem
  onboardingu) wymaga `_AUTHED`, czyli poprawnego `app.verify_pin` w tym
  procesie; `_refresh_pin_proof` odświeża dowód w brokerze tylko dla
  odblokowanego panelu. Nieudana weryfikacja zeruje `_PANEL_PIN`, `_AUTHED`
  i usuwa dowód (`_forget_pin_proof`), sukces (także pierwszy PIN) ustawia
  dowód; `_set_pin` autoryzuje panel. `_panel_pin_required` dokłada PIN do
  wywołań `control_ipc`.
- **Wayfire tylko przez brokera** (`broker_core.py`, `kiosk_block.py`,
  `linux_broker.py`). `kiosk_block.py` nie trzyma już migawki w runtime
  użytkownika ani nie woła Wayfire bezpośrednio - prosi brokera o
  `kiosk_lock`/`kiosk_restore`. Migawka skrótów leży w
  `/var/lib/jellyfishpc/runtime/wayfire-bindings-<uid>.json` (0600 root).
  `kiosk_restore` jest dozwolone bez PIN-u tylko gdy: brak migawki,
  `active=false`, albo plan jest aktywny i pozostał czas **oraz** nie ma na
  ekranie zmapowanego okna `Jellyfish Lock` (pauza `Jellyfish Pause` może być
  wznowiona). Poprawny PIN (`verify_pin`) i uprawniona mutacja czasu dają
  120-sekundowy grant. Wątek `WayfireEnforce` co 2 s przywraca „none” na
  wszystkie opcje-skróty Wayfire (także te, które w chwili blokady były
  `none`/puste - znane opcje pluginów plus wartości `default` z tokenami
  `<super>`/`KEY_`/`BTN_`/`swipe `), dopóki migawka istnieje i nie ma grantu
  ani `active=false`. Ten sam wątek przywraca fokus oknom `Jellyfish Lock` i
  `Jellyfish Pause`, jeśli dziecko przełączy fokus przez gniazdo Wayfire.
  Skróty `nest`/`command/binding_*` itd. są w migawce, więc po odblokowaniu
  wracają oryginalne wartości. Bezpośrednie IPC Wayfire i `xdotool` zostały
  w `kwin_kiosk.py` wyłącznie do utrzymania własnego okna blokady (ta sama
  sesja użytkownika i tak ma dostęp do kompozytora; broker egzekwuje stan).
- **Watchdog roota** (`linux_watchdog.py`). `_app_running(uid,
  expected_display)` sprawdza pierwszy argument skryptu (`main.py`), odrzuca
  `-c`/`-m`/nieznane flagi (podrobiony `python x.py ... main.py` nie
  przechodzi), wymaga DISPLAY/XDG_RUNTIME_DIR zgodnych z kompozytorem, a
  procesy w stanie `T`/`t` (kill -STOP) dostają SIGCONT i SIGKILL zamiast
  być uznawane za żywe. Świeżość procesu potwierdza heartbeat z brokera
  (`/var/lib/jellyfishpc/runtime/heartbeat-linux-<uid>`) albo wiek < 60 s.
  `_cleanup_user_persistence` usuwa drop-iny/maskę `jellyfishpc.service` i
  wpisy autostartu w HOME przez dirfd z `O_NOFOLLOW` + `daemon-reload`/
  `reset-failed`, więc dziecko nie może podmienić ExecStart ani zamaskować
  usługi.
- **Blokada pojedynczej instancji** (`single_instance.py`). Lock leży w
  `$XDG_RUNTIME_DIR/jellyfishpc.lock` (albo `/run/user/<uid>/...`), jest
  otwierany z `O_NOFOLLOW|O_CLOEXEC`, sprawdzany `S_ISREG`/właściciel/
  `nlink==1`, tworzony 0600 i trzymany przez `flock` (nie można podmienić
  pliku w `/tmp`).
- **Rootowy inhibitor idle** (`install_arch.sh`). Poprzedni
  `jellyfish-no-idle.service` był transient user unitem - dziecko mogło go
  zatrzymać. Nowy `jellyfishpc-inhibit.service` działa jako root:
  `systemd-inhibit --what=idle --mode=block --who=JellyfishPC "--why=..."
  /usr/bin/sleep infinity`, `Restart=always`, `NoNewPrivileges=yes`,
  `WantedBy=multi-user.target`. Instalator włącza go (`enable --now`,
  `try-restart`), zatrzymuje stary transient `jellyfish-no-idle.service`,
  czyści autostart i drop-iny w HOME przez `runuser` jako właściciel konta
  (`_as_invoker`, bez podążania za symlinkami roota) oraz sprawdza
  `[OK]/[BŁĄD]` aktywność inhibitora i brokera.
- **Świadome ograniczenia/dokumentacja.** `secret_store.py` na Linuxie w
  brokerze pracuje z `JELLYFISHPC_USE_KEYRING=0` i zapisuje sekrety jako
  `plain1:` (base64) w `/var/lib/jellyfishpc/config/firebase.json` (0600
  root, katalog 0700) - usługa roota nie ma sesyjnego keyringa, a dziecko
  nie ma dostępu do pliku; nie jest to szyfrowanie (root i tak odczytałby
  klucz). Hash PIN-u nie opuszcza brokera; 4-cyfrowy PIN jest nadal
  ograniczony blokadą prób brokera (brak łamania offline bez roota).
  `kwin_kiosk.py` nadal woła Wayfire IPC/`xdotool` dla własnego okna blokady.

# NAPRAWY (2026-12-15, cd.) - „Zablokuj teraz” z panelu, pauza i Wayfire

- **„Zablokuj ekran” dawał tylko toast „OK”** (`ipc_backend.py`,
  `control_ipc.py`, `startup.py`, `tray_app.py`). Panel Electrona to osobny
  proces, a `ipc_backend` jest jego dzieckiem - `account.lock_now` tworzył
  ekran blokady w tym procesie, więc po zamknięciu panelu blokada ginęła
  razem z nim. Teraz główna aplikacja otwiera lokalne gniazdo sterowania
  (Unix socket w `XDG_RUNTIME_DIR`, uprawnienia 0600), a `ipc_backend`
  wysyła tam `lock_now`. Blokada powstaje w głównym procesie (tray + timer),
  a jeśli aplikacja nie działa, panel dostaje błąd zamiast fałszywego „OK”.
  Na Windowsie zachowanie bez zmian.
- **„Wznów” na pauzie był nieklikalny** - blokada z procesu panelu
  trzymała `grab_set_global` nad pauzą z głównego procesu. Po przekazaniu
  blokady do jednego procesu konflikt zniknął; dodatkowo `_pause_usage`
  nie otwiera pauzy, gdy `LockOverlay._active` jest aktywne (blokada ma
  pierwszeństwo), a `tray.lock_now()` przed pokazaniem blokady zamyka
  aktywną pauzę.
- **Super / Alt+Tab / Ctrl+Esc / Super+Q omijały blokadę na Wayfire**
  (`kiosk_block.py`). Ta sesja to FlowOS/Wayfire (wlroots), nie KDE, więc
  `org.kde.KGlobalAccel` ani skrypt KWin nie działają. Wayfire ma IPC
  (`WAYFIRE_SOCKET`, 4-bajtowa długość + JSON): `wayfire/list-config-options`
  i `wayfire/set-config-options`. Przy blokadzie/pauzie wszystkie aktywatory
  klawiaturowe (`command/binding_*`, `core/close_top_view`, `expo/toggle`,
  `grid/*`, `wm-actions/*`, `vswitch/*` itd.) dostają `none`, a oryginały
  są zapisywane do migawki w runtime użytkownika i przywracane przy
  odblokowaniu. `reset()` przy starcie (i `atexit`) przywraca migawkę,
  gdy poprzednia instancja została zabita w trakcie blokady. `focus_buttons`
  i opcje modyfikatorów (`alpha/modifier`, `zoom/modifier`) są pomijane,
  żeby klikanie myszą i wygląd działały normalnie.

# NAPRAWY (2026-12-15) - autostart naprawdę startuje

- **Rootowy watchdog nie widział żadnej sesji na systemd 256+**
  (`linux_watchdog.py`). Identyfikatory sesji mają postać `c3`/`c4`, a
  parser wymagał samych cyfr (`session_id.isdigit()`), więc odrzucał
  wszystkie sesje i nigdy nie próbował uruchomić aplikacji - objawiał się
  dokładnie jak „aplikacja nie bootuje z systemem”. Teraz akceptowany jest
  każdy identyfikator `[A-Za-z0-9_.-]+`.
- **`install_arch.sh` przy `sudo ./install_arch.sh` ustawiał
  `INVOKER_UID=0`** (root). Skutki: `trusted_uid` dostawał 0, a warunek
  `INVOKER_UID -ne 0` pomijał `systemctl --user enable jellyfishpc.service`
  - user unit nie był włączany dla prawdziwego konta. Konto wywołujące
  ustalamy teraz z `SUDO_USER` / `DOAS_USER` / `PKEXEC_UID` / `logname`.
- **Pętla dwóch mechanizmów startu**: przy logowaniu root watchdog mógł
  uruchomić aplikację bezpośrednio (Wayland), zanim zrobił to user unit;
  przegrany proces kończył się kodem 0 (single-instance), a `Restart=always`
  wznawiał go co 2 s. Dodane `RestartPreventExitStatus=0` w
  `install_arch.sh` i `packaging/jellyfishpc.service`.
- **Stare skrypty KWin wyładowywane przy starcie**: `kwin_kiosk.py` ma
  jawną nazwę pluginu (`PLUGIN_NAME="jellyfish-kiosk"`), przed ładowaniem
  wyładowuje wcześniejszy skrypt `""` (dopasowujący po klasie - łapał
  powiadomienia i robił z nich pełny ekran z animacją pulpitu) oraz własny
  z poprzedniego uruchomienia; `cleanup_legacy_async()` wołane z `main.py`
  przy starcie. Log: `kiosk.legacy_script_unloaded`,
  `kiosk.load_script_failed`.
- **Powiadomienia mają WM_CLASS `JellyToast`** (`overlay.py`,
  `countdown_window.py`, `tk_manager.create_toplevel(..., name, class_)`)
  zamiast `jellyfish` - nie łapią ich reguły okienne KDE dla aplikacji.

# NAPRAWY (2026-12-14) - autostart z systemem

- **User unit uruchamiał `main.py` bezpośrednio - z pominięciem wykrywania
  `DISPLAY`.** Przy logowaniu na Waylandzie `DISPLAY`/`XAUTHORITY` bywa
  nieobecne w środowisku menedżera użytkownika, więc Tk rzucał `TclError`,
  a `Restart=always` odtwarzał ten sam błąd co 2 s (wygląda jak brak
  autostartu). Teraz `ExecStart` wskazuje `run_linux.sh` (źródła) albo
  `jellyfishpc` (pakiet), a te skrypty wykrywają gniazdo X11 i plik
  Xauthority. Restarty robi systemd (`JELLYFISHPC_WATCHDOG=0`), więc pętla
  w launcherze jest wyłączona - nie dublujemy watchdogów.
- **`WantedBy=graphical-session.target` zamienione na `default.target`.**
  KDE Plasma nie zawsze aktywuje `graphical-session.target`, a wtedy
  `enable` tworzył wpis, który nigdy nie startował. `default.target` jest
  uruchamiany razem z menedżerem użytkownika na każdym pulpicie.
- **Launcher pakietu (`/usr/bin/jellyfishpc`) nie obsługiwał braku
  `DISPLAY`.** Dodane to samo wykrywanie gniazda X11 / `xauth_*` i
  czytelny komunikat po ~20 s zamiast pętli `TclError`.
- **Diagnostyka instalatora sprawdza teraz wszystkie elementy**: czy
  istnieje `/usr/lib/systemd/user/jellyfishpc.service`, czy
  `run_linux.sh` w katalogu instalacji jest wykonywalny, czy istnieje
  `jellyfishpc-autostart` i w jakim stanie (`is-enabled`) jest user unit
  dla konta instalatora. Wcześniej brak któregokolwiek z nich nie był
  raportowany.
- **`jellyfishpc-doctor` pokazuje `journalctl --user -u jellyfishpc`**,
  gdy unit nie jest `active`, oraz weryfikuje, że `ExecStart` wskazuje na
  istniejący, wykonywalny plik (po zmianie ścieżki unit potrafi „wisieć”
  na nieistniejącym pliku).
- **Autostart nie działał, choć instalator mówił „gotowe”**: teraz
  `install_arch.sh` po instalacji sprawdza i wypisuje stan każdego
  mechanizmu (`[OK]`/`[BŁĄD]`): root watchdog enabled+active, wpis
  `/etc/xdg/autostart`. Wcześniej błąd `systemctl enable` albo brak wpisu
  nie były w ogóle raportowane.
- **Brakowała usługa użytkownika w wersji źródłowej.** `install_arch.sh`
  nie instalował `/usr/lib/systemd/user/jellyfishpc.service`, więc
  `jellyfishpc-autostart` zawsze spadał na zwykły launcher (bez
  `Restart=always`), a root watchdog próbował `systemctl --user start`
  cztery razy na darmo. Teraz unit jest instalowany (ścieżki źródłowe,
  venv) i włączany dla konta, które uruchomiło instalator.
- **Brak `jellyfishpc-autostart` w wersji źródłowej.** Wpis XDG wskazywał
  launcher bezpośrednio. Teraz instalowany jest helper (jak w pakiecie),
  a `.desktop` woła jego.
- **`run_linux.sh` kończył się kodem 1, gdy `DISPLAY` jeszcze nie było.**
  Przy autostarcie na Waylandzie (XWayland startuje chwilę później) wpis
  po prostu umierał - to najbardziej prawdopodobna przyczyna „autostart
  nie działa”. Teraz skrypt szuka gniazda X11 (`/tmp/.X11-unix/X*`) i pliku
  Xauthority (`/run/user/<uid>/xauth_*`, tak trzyma go KDE), a dopiero po
  ~20 s rezygnuje z czytelnym komunikatem.
- **`.desktop` był mniej kompatybilny**: `Exec` miał całą ścieżkę w
  cudzysłowie, brakowało `TryExec`, `X-GNOME-Autostart-Phase`,
  `X-KDE-autostart-after=panel` i `X-KDE-autostart-phase=2`. Teraz są.
- **Nowe polecenie `jellyfishpc-doctor`** (`jellyfishpc_doctor.sh`,
  instalowane też z `PKGBUILD`): pokazuje sesję (`DISPLAY`, Wayland,
  `XDG_CURRENT_DESKTOP`), wpisy autostartu (`Hidden=true`!), launchery,
  venv, user unit, usługi systemowe (jako root), proces aplikacji oraz
  ostatnie linie `app_debug.log`/`watchdog.log`. Bez tego każde „nie
  działa” wymagało zgadywania.

# NAPRAWY (2026-12-14) - blokada i pauza to BLOKADA, nie okna (KDE)

- **Ekran blokady i pauzy przestały być „oknami”**: nowy `kwin_kiosk.py`.
  Okno nie jest już tylko pełnoekranowym prostokątem - dostaje cechy
  prawdziwej blokady. W sesji KDE (X11 i Wayland) KWin dostaje skrypt
  D-Bus (`org.kde.KWin.Scripting`), który dla okna o captionie
  `Jellyfish Lock` / `Jellyfish Pause` ustawia `skipTaskbar`,
  `skipSwitcher`, `skipPager`, `noBorder`, `keepAbove`, pełny ekran i
  aktywuje je. Bez tego blokada bywała pod innym oknem (ochrona KWin przed
  „kradzieżą fokusu”), widoczna w pasku zadań i na liście Alt+Tab.
- Okno ma teraz typ `splash` (bez ramki, poza paskiem zadań) i jest
  oknem **zarządzanym** - tylko takie dostaje fokus klawiatury na
  Waylandzie. Jeśli `splash` nie dostanie fokusu, `kwin_kiosk.enforce_async`
  po 1,2 s wraca do typu `normal` i wymusza aktywację.
- Skrypt KWin ładuje się **raz** i potem tylko uruchamia (`Script.run`),
  więc długa blokada nie zaśmieca KWin setkami skryptów. Obsługiwane są oba
  formaty odpowiedzi `loadScript` (KWin 5 i 6).
- **Wykrywanie sesji Wayland jest odporne na brak zmiennych środowiskowych**
  (autostart, systemd --user, Watchdog): sprawdzane jest też gniazdo
  `/run/user/<uid>/wayland-*`. Wcześniej taka sesja była brana za X11, okno
  było `overrideredirect` (niezarządzane przez KWin) - nie dostawało fokusu
  i wyglądało jak zwykłe okno, które można zostawić w tle.
- **Diagnostyka**: po pierwszym pokazaniu blokady w `app_debug.log` jest
  wpis `kiosk.session` (typ sesji, KDE, KWin, gdbus), a przy każdym
  pokazaniu `kiosk.apply` z `ok: True/False`. Bez tych dwóch linii nie da
  się zdalnie ustalić, czemu blokada zachowuje się jak okno.
- Windows bez zmian: `overrideredirect` + `-topmost`, jak dotychczas.

# NAPRAWY (2026-12-13) - Arch: blokada, zrzut tła, skakanie pulpitu, SFX

- **Ekran blokady naprawdę blokuje (X11)**: na X11 okno zostaje
  `overrideredirect` + `grab_set_global`. Wcześniej grab był jednorazowy i
  potrafił się nie udać („grab failed: another application has grab”) -
  ekran był widoczny, ale Alt+Tab/Super działały. Dodane `_install_grab`
  (ponawianie do 12× co 300 ms) i odzyskiwanie fokusu/grabu w `keep_on_top`.
- **KDE (X11 i Wayland)**: `kiosk_block` nie jest już no-opem - `lock()` /
  `unlock()` wołają `org.kde.KGlobalAccel.blockGlobalShortcuts` przez
  `qdbus6`/`qdbus`/`gdbus` (licznik zagnieżdżeń). `main.py` przy starcie robi
  `reset()`, więc skróty nie zostają wyłączone po zabiciu aplikacji.
- **Wayland**: okno blokady jest zwykłym oknem `-fullscreen` (okno
  `overrideredirect` nie dostaje fokusu klawiatury od KWin - nie dało się
  wpisać PIN-u). Wybór jest teraz zależny od sesji (`_is_wayland_session`),
  a nie od platformy.
- **Skakanie pulpitu przy powiadomieniu**: `ToastPopup` nie animuje już
  geometrii (`win.geometry` co 16 ms) - na Linuxie okno powstaje od razu na
  docelowej pozycji i tylko się rozjaśnia (`-alpha`). Okno ma typ
  `notification`, więc KWin nie traktuje go jak zwykłego okna aplikacji.
  `CountdownToast` dostał to samo, a jego ikona jest przerysowywana tylko przy
  zmianie koloru (wcześniej 33 nowe `PhotoImage` na sekundę).
- **Blokada nie „przeskakuje” i nie mruga**: `keep_on_top` na Linuxie podnosi
  okno tylko wtedy, gdy fokus naprawdę uciekł, a aktywacja przez KWin ma
  ograniczony budżet prób (wcześniej co 2 s startowały dwa procesy `gdbus` i
  fokus był wymuszany 400 razy na minutę).
- **Zrzut ekranu tła**: `_linux_desktop_screenshot` próbuje po kolei
  Spectacle `-b -n -f -o`, Spectacle bez `-n`, `grim`, `gnome-screenshot`,
  `scrot`, ImageMagick `import`. Każdy wynik walidowany (czy PNG się otwiera
  i nie jest jednolity). Próg „pustego zrzutu” zaostrzony (`high <= 10`,
  `diff <= 3`), żeby ciemna tapeta nie była podmieniana na tło wodne.
- **HiDPI**: `_crop_monitor` skaluje współrzędne logiczne (`kscreen-doctor`)
  do fizycznego rozmiaru zrzutu - przy 125/150/200% tło było przesunięte.
- **Monitory bez KDE**: `_enum_monitors_linux` ma fallback na
  `xrandr --query`.
- **Powiadomienia i licznik mają dźwięk**: nowy `notify_sound.py` - gdy
  `pygame.mixer` nie odtworzy pliku, gra systemowy odtwarzacz (`pw-play`,
  `paplay`, `ffplay`, `mpv`, `mpg123`, `aplay`) albo generowany WAV.
  Wcześniej fallback to był `winsound` (na Linuxie nie istnieje), więc 15/2
  min i odliczanie 30→0 były nieme. `_play_sound_sync` sprawdza po 150 ms
  `get_busy()` - ciche `play()` też przechodzi na fallback.
  `aplay` jest ostatni i ma twardy timeout: zawieszone urządzenie audio
  blokowało wcześniej cały łańcuch dźwięków.
- **Panel admina: nieklikalne pole PIN-u**: okno panelu (Electron lub Tk)
  otwierane z zasobnika nie dostawało fokusu od KWin, a osierocony grab Tk
  (po nieudanej pauzie/blokadzie) potrafił przechwytywać całe wejście.
  Teraz `tk_manager.release_stale_grab()` zwalnia grab niewidocznego okna
  przed otwarciem panelu, okno Electrona jest pokazywane i aktywowane po
  `ready-to-show`, a w Tk fokus pola PIN jest wymuszany po zmapowaniu okna
  (kliknięcie w kartę PIN też ustawia kursor). W rendererze cyfry i Enter
  działają nawet bez kliknięcia w input.
- **„Wstrzymaj używanie” nic nie robiło**: naprawione. Overlay powstaje
  NATYCHMIAST (wcześniej kilkusekundowy zrzut/rozmycie tła wykonywał się
  PRZED utworzeniem okna), tło jest dokładane w wątku `PauseBackground`, a
  błąd tła nie zamyka już karty z „Wznów”. `show()` wykrywa i usuwa martwy
  wpis `_active` (także okno istniejące, ale niewidoczne - ono trzymało
  grab). Gdy licznik był „paused” bez okna, `_pause_usage` sam wznawia
  licznik i pokazuje pauzę ponownie zamiast cicho wracać. Pauza ma tytuł
  `Jellyfish Pause` i jest aktywowana przez KWin
  (`_activate_window_via_kwin(caption)`), a każde pokazanie jest logowane
  (`pause_usage.requested`, `pause_overlay.window_created`).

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

# Arch/KDE: tło zrzutu, „to blokada, nie okno”, pasek przewijania, powiadomienia

1. **Tło blokady/pauzy to prawdziwy zrzut pulpitu** (`lock_overlay.py`,
   `pause_overlay.py`)
   - Zrzut startuje RÓWNOLEGLE z budową okna, a jego wynik jest używany
     tylko wtedy, gdy powstał PRZED zmapowaniem okna (`_raw_at <=
     _mapped_at`). Zrzut zrobiony później zawiera nasze własne okno i był
     odrzucany jako „pusty” - stąd brak tła przy działającej blokadzie.
   - Gdy zrzut się spóźni/nie uda się, tło bierze `_kde_wallpaper_image()`
     (tapeta z konfiguracji Plazmy), a dopiero na końcu gradient wodny.
   - Usunięto przezroczystość okna pauzy (`-alpha 0.0` + `_reveal`): Tk na
     X11/XWayland nie gwarantuje jej przed zmapowaniem, więc okno mogło
     być widoczne w zrzucie i blokować wejście do czasu „odsłonięcia”.
   - `_screenshot_commands()`: na KDE najpierw Spectacle (3 warianty
     argumentów), potem `kgrim`, dalej grim/gnome-screenshot/scrot/import;
     wynik każdej próby jest walidowany (obraz musi się otworzyć i nie być
     jednolitą czernią), a przebieg trafia do `app_debug.log` jako
     `screenshot`.
2. **Blokada jest blokadą, nie oknem** (`kwin_kiosk.py`)
   - Skrypt KWin dopasowuje okna WYŁĄCZNIE po dokładnym tytule
     (`Jellyfish Lock` / `Jellyfish Pause`). Dopasowanie po klasie procesu
     łapało także okienka powiadomień i robiło z nich pełny ekran
     z aktywacją (KWin animował przy tym cały pulpit).
   - `enforce_async` powtarza skrypt 6× (0-6 s), a po powrocie do typu
     `normal` natychmiast go ponawia; przy niepowodzeniu okno wraca do typu
     `splash`, więc nie zostaje zwykłym oknem z ramką.
   - `loadScript` idzie przez `_dbus_kwin()`: `gdbus`, a bez niego
     `qdbus6`/`qdbus`. Nieudane ładowanie jest cache'owane (3 próby / 2 min),
     żeby każda blokada nie uruchamiała kilku procesów D-Bus.
3. **Pasek przewijania w panelu rodzica** (`electron/renderer/shared.css`,
   `electron/main.js`)
   - Pełne style `::-webkit-scrollbar` (tor, thumb, hover) dla `.scroll`,
     `.check-list`, `.wiz-body`, `.modal`, `scrollbar-gutter: stable`
     i `min-height: 0` w `.content` - pasek nie nachodzi na karty.
   - Na Linuksie `disable-features=OverlayScrollbar`, bo przezroczyste
     paski Chromium wyglądały jak zepsute.
4. **Powiadomienia nie ruszają pulpitu** (`overlay.py`, `countdown_window.py`)
   - Okno powiadomienia jest override-redirect i powstaje od razu na
     docelowej pozycji i przezroczystości - bez animacji geometrii i bez
     klatek alphy (każda taka zmiana przechodzi przez kompozytor KWin
     i wyglądała jak animacja całego ekranu).
   - Na KDE nie ustawiamy `-type notification` (zbędna informacja dla
     kompozytora); okno i tak nie jest zarządzane, więc nie ma ramki,
     wpisu w pasku zadań ani na liście Alt+Tab.

# Wayfire/FlowOS: niewidoczna blokada po szybkim restarcie + fokus okna

Problem: po `kill -9` i ponownym starcie (np. przez watchdog) Wayfire
rejestrował okno `Jellyfish Lock`/`Jellyfish Pause` jako widok z
`mapped=false` (stary widok dla tego samego XID `8388614`), `_NET_ACTIVE_WINDOW`
zostawało na `0x200005`, a `win.focus_displayof()` w Tk zwracało prawdę.
Efekt: ekran blokady istniał w X, ale nie był rysowany ani aktywny -
użytkownik widział pulpit, a `xdotool windowactivate/windowraise/windowfocus`
nie pomagały (kompozytor ignorował).

- `kwin_kiosk.py` (tylko gdy `is_wayfire_session()` i nie KDE; KDE/Windows
  bez zmian):
  - `wayfire_view_state(caption)` - odczyt realnego stanu widoku z Wayfire
    IPC (`window-rules/list-views`: `id`, `mapped`, `activated`, `fullscreen`),
    dopasowanie po dokładnym tytule.
  - `wayfire_focus_id(id)` / `wayfire_activate(caption)` - aktywacja przez
    `window-rules/focus-view` (`id` jako uint64).
  - `_enforce_wayfire(win, caption)` zamiast skryptów KWin: harmonogram
    0/500 ms tylko obserwuje, 1200/2200/3500/5500 ms naprawia - przy
    `mapped=false` lub utracie `fullscreen` robi `withdraw()`+`deiconify()`
    (max 2 razy), przywraca geometrię z `win._jellyfish_geometry`
    (`prepare_window`), a potem sprawdza 250/700/1500/3000 ms; przy braku
    `activated` woła `focus-view`. Logi: `kiosk.wayfire`,
    `kiosk.wayfire_remap`, `kiosk.wayfire_error`.
  - `activate(caption)` na Wayfire używa `wayfire_activate` zamiast D-Bus
    KWin.
- Testy na FlowOS/Wayfire: 8 szybkich restartów (przerwa 0,4 s) - wszystkie
  końcowo `FOCUSED`, widok `mapped=True, activated=True, fullscreen=True`
  (remap w iteracjach z `mapped=false`); pełny cykl panel → „Zablokuj teraz”
  → PIN 1234 → drugi Enter (30 min) → unlock; pauza → „Zablokuj teraz” →
  unlock (pauza zniknęła, skróty wróciły, migawka usunięta). Na tej
  maszynie brak KDE/KWin, więc ścieżka KWin nie była tu testowana.
- `NOTES_TESTY_VM.md` pkt 19: dopisano sposób sprawdzenia remapu.

# Licznik „Koniec czasu” nie znikał po dodaniu czasu (panel Electrona)

Problem: przy pozostałych ~0 min zaczynało się odliczanie „Koniec czasu”
(okienko na dole), a po dodaniu minut z Panelu Rodzica okienko zostawało,
timer dalej liczył do zera i po chwili pojawiała się blokada mimo dodania
czasu. W logach widać było, że panel dodał czas, ale po ~2 s profil wracał
do poprzedniej wartości.

- Przyczyna: panel Electrona to osobny proces, a jego `ipc_backend.py` ma
  własny `ConfigManager` (`_cfg()` tworzy nowy obiekt i zapisuje profil).
  Główny proces (`main.py`) trzyma swój `ConfigManager` w pamięci i co
  sekundę zapisuje go w całości, nadpisując dodany czas. Do tego główny
  timer nigdy nie dostał `reset_warnings()`, więc odliczanie i blokada
  szły dalej, mimo że w pliku profilu był już nowy czas.
- `ipc_backend.py` (tylko Linux): `account.add_minutes` i
  `account.remove_minutes` idą przez `control_ipc.request("add_minutes" /
  "remove_minutes", ...)` do głównego procesu. Gdy gniazdo
  `control_ipc` nie istnieje (główna aplikacja nie działa) - zapis idzie
  bezpośrednio do profilu jak dotąd; gdy istnieje, a żądanie się nie uda -
  zwracany jest błąd (`RuntimeError`) zamiast cichego „OK”. Windows bez
  zmian.
- `startup.py`: `control_ipc.start_server` obsługuje teraz `add_minutes`
  i `remove_minutes` (`_control_minutes`): zmienia czas w głównym
  `config`, woła `timer.reset_warnings()` (anuluje odliczanie i podbija
  `_end_generation`, więc stara sekwencja końca czasu jest przestarzała)
  i wysyła stan do Appwrite.
- `countdown_window.py`: `CountdownToast._create` sprawdza `_cancelled`
  przed budową okna (gdy odliczanie anulowano, zanim Tk wykonało zadanie),
  a `tick()` przy `_cancelled` niszczy okno i ustawia `_done_evt`.
- Test na FlowOS/Wayfire (prawdziwy panel Electrona): profil ustawiony na
  0,30 min → przy 0 min okienko „Koniec czasu - 25s” widoczne, w panelu
  logowanie PIN-em 1234 → „Dodaj czas” +5 min → po kliknięciu „Potwierdź”
  okienko natychmiast znika, okna `Jellyfish Lock` brak, skróty Wayfire
  nietknięte, panel pokazuje „5 min”, profil ~5 min
  (`today_countdown_available: True`). Odejmowanie −1 min z panelu
  również działa (profil 3,5 min).

## 2026-12-18 - autostart z systemem + biała obwódka ikon w plikach

- **Autostart nie startował z systemem.** Przyczyna: wygenerowany przez
  `install_arch.sh` helper `/usr/local/bin/jellyfishpc-autostart` miał błąd
  składni - pętla `while` była zamknięta przez `fi` zamiast `done` (linia 14).
  Wpis XDG `/etc/xdg/autostart/jellyfishpc.desktop` kończył się kodem 2
  (`syntax error near unexpected token 'fi'`), a obie usługi
  (`jellyfishpc-source-watchdog.service` systemowa i user
  `jellyfishpc.service`) były `disabled`. Poprawiono heredoc w
  `install_arch.sh` (`done`), zainstalowano poprawiony helper (`sh -n` OK),
  włączono obie usługi (`enable --now` / `enable`) i wystartowano user unit.
  Aplikacja wstaje jako proces `main.py` w `jellyfishpc.service`; rootowy
  watchdog startuje równolegle, ale druga instancja kończy się kodem 0
  (single-instance), więc nie ma pętli restartów.
- **Ikony: biała obwódka wypalona w plikach.** `assets/logo.png` (500x500,
  czarna meduza) i `icon.ico` (256x256, fioletowa meduza) nie miały żadnej
  obwódki; `icon.ico` zawierał tylko jeden rozmiar 256x256. Wygenerowano
  nowe pliki z białą obwódką (dylatacja kanału alfa i biała warstwa pod
  oryginałem, przezroczyste tło): `logo.png` - promień 12 px w skali 500,
  `icon.ico` - skala 86% + promień 8 px, rozmiary 16/24/32/48/64/96/128/256.
  Zaktualizowano kopie w `arch-linux/assets/`, `arch-linux/assets/icons/`,
  `arch-linux/electron/assets/`, a także odpowiedniki w katalogu głównym
  repo (`assets/`, `assets/icons/`, `electron/assets/`). Obwódka jest stała
  - nic nie jest dorysowywane w runtime.
- **Brak odwracania kolorów niszczącego obwódkę.** `branding.get_logo_photo`
  przy `invert=True` (ekran blokady, ciemny motyw) odwracał kolory, co z
  białej obwódki robiło czarną; dodano `_has_white_outline()` - gdy logo ma
  wypaloną białą obwódkę, `invert` jest pomijany. W
  `electron/renderer/shared.css` usunięto `body[data-theme="dark"]
  .logo-img { filter: invert(1) brightness(1.8); }`.

### 2026-12-18 - ikona tray migała / nie pojawiała się na pasku FlowOS

- Przyczyna 1: w HOME została **stara instalacja użytkownika**
  (`~/.local/lib/jellyfishpc`, `~/.local/bin/jellyfishpc`) z własnym
  `tray_app.py`, który dorysowywał obwódkę w locie (`_add_outline`,
  `ImageFilter.MaxFilter`) i zapisywał ją do cache
  `~/.local/share/jellyfishpc/tray-icons`. Usunięto tę kopię, launcher i
  cache; od teraz działa wyłącznie `/usr/local/share/jellyfishpc`.
- Przyczyna 2: `tray_app.py` w repo nie miał obsługi `IconThemePath` -
  panel FlowOS (AppIndicator) nie potrafi wczytać tymczasowej ścieżki z
  `IconName`, więc ikona była niewidoczna. Dodano zapis ikony do
  `~/.local/share/jellyfishpc/tray-icons/hicolor/NxN/apps/jellyfishpc.png`
  oraz ustawianie `set_icon_theme_path` / `set_icon("jellyfishpc")` po
  każdej zmianie ikony (obwódka pochodzi wyłącznie z pliku, bez
  dorysowywania).
- Przyczyna 3 (miganie): pętla `_icon_loop` co sekundę ustawiała
  `self._icon.icon`, co w pystray zapisuje nowy plik tymczasowy i nadpisuje
  nazwę z motywu. Teraz ikona jest ustawiana tylko przy zmianie (porównanie
  sygnatury), a ikona motywu jest potwierdzana po starcie kilka razy.
- Obwódka w plikach pogrubiona: `logo.png` - łącznie ~20 px w skali 500,
  `icon.ico` - łącznie ~12 px w 256 (rozmiary 16/24/32/48/64/96/128/256).
  Zaktualizowano też `Jellyfish Logo.png` w repo.

### 2026-12-19 - brak zdjęcia w tle blokady i wstrzymania (brak WAYLAND_DISPLAY)

- Przyczyna: proces aplikacji uruchomiony przez rootowy watchdog systemowy
  dostawał tylko `DISPLAY=:0` i `XDG_RUNTIME_DIR=/run/user/1000`, bez
  `WAYLAND_DISPLAY`. Wtedy `grim` nie łączył się z Wayfire (zostawał czarny
  zrzut z XWayland / brak zrzutu), a w logu pojawiało się
  `zadne narzedzie nie zrobilo zrzutu` lub `zrzut jest jednolity/czarny`.
- Poprawka:
  - `lock_overlay.py`: nowa funkcja `_screenshot_env()` uzupełnia
    `WAYLAND_DISPLAY` z `/run/user/<uid>/wayland-*` (bez `.lock`);
    `_linux_desktop_screenshot()` uruchamia narzędzia z tym środowiskiem.
  - `linux_watchdog.py`: `_start_direct()` uzupełnia `WAYLAND_DISPLAY`
    i `XDG_SESSION_TYPE=wayland`, gdy sesja jest waylandowa.
  - `run_linux.sh`: dodano `detect_wayland()`.
- Wdrożono do `/usr/local/share/jellyfishpc`, zrestartowano usługi.
  Proces aplikacji ma teraz `WAYLAND_DISPLAY=wayland-1`,
  `XDG_SESSION_TYPE=wayland`; log: `zrzut OK: grim (wlroots) (3440x1440)`.

### 2026-12-19 - pakiet Flatpak (manifest + bundle lokalny)

- Dodano `arch-linux/flatpak/`:
  - `io.github.MaciekGos.JellyfishPC.yml` - manifest Flatpaka
    (`org.freedesktop.Platform` 26.08, `org.freedesktop.Sdk` 26.08), który
    dobudowuje brakujące w runtime składniki: `libappindicator3` + typelib
    (shared-modules), PyGObject 3.58.2, Tcl/Tk 8.6.16, moduł `_tkinter`
    (Python 3.14.10) oraz zależności pip (`python3-requirements.yaml`,
    koła manylinux/pure-python z hashami).
  - `io.github.MaciekGos.JellyfishPC.metainfo.xml`, `.desktop`, ikony
    (512/256/128/64), launcher `jellyfishpc.sh`, `build-flatpak.sh`.
- `finish-args`: `--share=ipc`, `--share=network`, `--socket=wayland`,
  `--socket=x11` (Tk/panel wymaga XWayland - NIE dodawać `fallback-x11`,
  bo przy dostępnym Waylandzie zeruje DISPLAY), `--socket=pulseaudio`,
  `--filesystem=home`, `--device=dri`, `--talk-name=org.kde.StatusNotifierWatcher`,
  `--talk-name=org.freedesktop.Notifications`, `--talk-name=org.freedesktop.secrets`,
  `--own-name=org.kde.*` (wildcard po myślniku jest odrzucany przez flatpak-builder).
- Build: `arch-linux/flatpak/build-flatpak.sh` (kopiuje drzewo do katalogu
  bez spacji, bo flatpak-builder inaczej zwraca `Invalid refspec`).
- Zweryfikowano lokalnie: `flatpak run io.github.MaciekGos.JellyfishPC`
  startuje w sandboxie (Tk okno wyboru języka, tray AppIndicator, log w
  `~/.var/app/io.github.MaciekGos.JellyfishPC/data/jellyfishpc/logs/`).
  Bundle: `arch-linux/dist-arch/io.github.MaciekGos.JellyfishPC.flatpak` (16 MB).
- Ograniczenia: w sandboxie brak `/var/lib/jellyfishpc`, brokera, rootowego
  watchdoga i inhibitora - aplikacja działa w trybie użytkownika
  (`USES_SHARED_CONFIG=False`, dane w `~/.var/app/<app-id>/data/jellyfishpc`).
- Uwaga dla publikacji na Flathub: licencja jest proprietary
  (`LicenseRef-proprietary`), a publiczne repo zawiera tylko README/LICENSE/logo
  i brak źródeł w manifeście (`type: dir`); Flathub wymaga otwartej licencji
  i publicznych, zdalnych źródeł - przed wysłaniem PR trzeba to rozstrzygnąć.
