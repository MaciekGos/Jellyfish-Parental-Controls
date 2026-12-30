# Notatki z testów wersji Arch na VM (JellyfishArch)

Aktualizowane na bieżąco. Ten plik jest tylko moją roboczą notatką - nie jest częścią aplikacji.

## Środowisko

- Host: Windows 11 26H2, VirtualBox **7.2.22**
- VM: `JellyfishArch`, 6 GB RAM, 4 CPU, SATA/AHCI, BIOS (nie EFI w VirtualBoxie),
  NAT z przekierowaniem `127.0.0.1:2222 -> guest:22`
- Guest Additions: **6.0.0** (za stare dla VBox 7.2) → `guestcontrol`, schowek i
  wspólne foldery **nie działają**. Jedyny kanał to klawiatura + `screenshotpng`.
- CLI VirtualBoxa **nie umie wstrzykiwać myszy** → do klikania w trayu potrzebny
  shell w gościu + `xdotool`.

## Ustalenia o dysku gościa

`fdisk -l /dev/sda`:

| part | rozmiar | typ |
|------|---------|-----|
| sda1 | 1024K | BIOS boot partition |
| sda2 | 300M | EFI system partition (FAT32, `mkfs.fat`) |
| sda3 | 39,7G | Arch Linux root |

- Root **nie jest ext4** - superblock pod 1024 B jest wyzerowany, a pod 64 KiB jest
  nagłówek **Btrfs** (`bytenr=0x10000`, `flags=1`, dalej `_BHRhS_M`).
  Czyli root = **Btrfs** (prawdopodobnie subwolumeny `@`, `@home`, ...).
- Alpine virt ISO nie ma modułu btrfs → nie da się zamontować. Użyłem Arch ISO.

## Reset hasła (plan)

1. Boot z Arch ISO (`archlinux-x86_64.iso`).
2. `mount -o subvol=@ /dev/sda3 /mnt` + ESP na `/mnt/boot`, `arch-chroot /mnt`.
3. `chpasswd` dla `dziecko` i `root`.
4. Włączyć `sshd` + wrzucić klucz publiczny do `authorized_keys`
   (`dziecko` i `root`), żeby dalej pracować po SSH, a nie „na ślepo”.
5. Reboot do Arch, `ssh -p 2222`.

## Hasła po resecie

- `dziecko`: `Dziecko#2026`
- `root`: `Root#2026`

(Zmienić po testach, jeśli VM ma zostać u użytkownika.)

## Do sprawdzenia (zadanie użytkownika)

1. Logowanie (PIN / ekran blokady) - ma działać jak na Windows.
2. Działanie aplikacji 1:1 z Windows: panel rodzica, limity, ciekawostki.
3. **Tray**: ikona + kliknięcia (menu) - na GNOME trzeba AppIndicator.
4. **Zrzut ekranu w tle blokady**: po poprawkach próbujemy kolejno
   `spectacle`, `grim`, `gnome-screenshot`, `scrot`, `import`, a na końcu
   `mss`. W VM bez KDE/GNOME zwykle nie ma żadnego z nich - doinstaluj
   `grim` (Wayland) albo `scrot` (X11) i sprawdź ponownie. Czarny/jednolity
   zrzut jest teraz odrzucany, więc zamiast czarnego prostokąta widać tło
   wodne (to zachowanie poprawne, nie błąd).
5. **Blokada na KDE (X11 i Wayland)**: sprawdzić Super, Alt+Tab, Alt+F4,
   Ctrl+Esc i Meta podczas blokady; po odblokowaniu skróty muszą wrócić.
   Na Waylandzie część skrótów obsługiwanych wprost przez KWin może
   zadziałać - to znane ograniczenie (pełny kiosk = sesja JellyfishPC Kiosk).
6. **Dźwięki**: ostrzeżenie 15 min i 2 min (`warn.mp3`) oraz odliczanie
   30→0 (`dzwonek.mp3`). Test bez pygame: tymczasowo przemianuj
   `~/.local/share/jellyfishpc/...` nie jest potrzebne - wystarczy
   `python3 -c "import notify_sound; notify_sound.warning_sound()"` w
   katalogu `arch-linux` (powinno być słyszalne).
7. **Brak „skakania” pulpitu**: powiadomienie o czasie ma się pojawić bez
   animowania całego ekranu; tło pod nim ma być statyczne.
8. **Pole PIN w panelu admina**: otworzyć panel z ikony w zasobniku i od
   razu kliknąć w pole PIN, wpisać 4 cyfry, Enter. Pole ma mieć kursor bez
   dodatkowego kliknięcia, a cyfry mają się pojawiać także wtedy, gdy okno
   początkowo nie ma fokusu. Jeśli nadal nie da się kliknąć - w
   `app_debug.log` szukać `stale_grab_released` (wtedy winna była blokada
   innego okna).
9. **„Wstrzymaj używanie”**: kliknąć w zasobniku - ekran pauzy ma pojawić
   się od razu (bez czekania na zrzut tła), z przyciskiem „Wznów”. Wznowić,
   potem wstrzymać DRUGI raz (musi zadziałać identycznie). W
   `app_debug.log` powinny być wpisy `pause_usage.requested` i
   `pause_overlay.window_created` z geometrią okna.
10. **Blokada/pauza ma być blokadą, nie oknem (KDE)**: przy aktywnym ekranie
    blokady sprawdzić, że (a) nie ma ramki okna i przycisku zamykania,
    (b) nie ma wpisu w pasku zadań, (c) Alt+Tab i Super nie przełączają do
    innej aplikacji, (d) pulpit i pasek są zasłonięte. W `app_debug.log`
    muszą być wpisy `kiosk.session` (z `kde_session: True`) oraz
    `kiosk.apply ... ok: True`. Jeśli `ok: False` - KWin nie przyjął
    skryptu: sprawdzić `qdbus org.kde.KWin /Scripting` i wersję Plazmy.
11. **Autostart z systemem**: zrestartować VM i zalogować się na konto
    dziecka - aplikacja ma się pojawić SAMA (bez klikania), a ikona w
    zasobniku ma być widoczna. Następnie:
    - `jellyfishpc-doctor` (jako dziecko) - wszystkie pozycje `[OK]`,
    - `sudo jellyfishpc-doctor` - watchdog i broker `active`,
    - `systemctl --user is-enabled jellyfishpc.service` → `enabled`,
    - `systemctl --user status jellyfishpc.service` → `active (running)`,
      a w `ExecStart` musi być `run_linux.sh` (źródła) albo `jellyfishpc`
      (pakiet) - nie `main.py`,
    - zabiwszy proces aplikacji (`pkill -f jellyfishpc/main.py`) sprawdzić,
      że wstaje ponownie w ciągu kilku sekund.
    Jeśli nie wstaje: `journalctl -u jellyfishpc-source-watchdog -n 50`
    oraz `jellyfishpc-doctor` - to wystarcza do ustalenia przyczyny.
12. Zrobić zrzuty ekranu na każdym kroku (dowód działania).
13. **Tło blokady/pauzy to zdjęcie pulpitu**: wejść w blokadę (albo pauzę)
    i sprawdzić, że w tle widać ROZMYTY PULPIT z tapetą/ikonami, a nie
    jednolity granat. W `app_debug.log` szukać wpisu `screenshot`:
    - `zrzut OK: Spectacle (KDE) ...` = działa,
    - `zadne narzedzie nie zrobilo zrzutu` = brak narzędzia (na KDE
      `sudo pacman -S spectacle`) albo proces nie widzi PATH,
    - `brak zrzutu i tapety` / `uzywam tapety jako tla` = zrzut się nie
      udał, więc użyta została tapeta KDE.
14. **Powiadomienia o czasie nie animują pulpitu**: poczekać na
    „Zostało 15 minut” (albo wywołać je sztucznie). Powiadomienie ma
    pojawić się od razu na dole ekranu i zniknąć po kilku sekundach -
    bez wsuwania, bez rozjaśniania i bez żadnej animacji pulpitu
    (pasek zadań, okna, tapeta mają stać w miejscu). Nie może też pojawić
    się wpis w pasku zadań ani na liście Alt+Tab.
15. **Autostart po pełnym restarcie**: po `sudo ./install_arch.sh` i
    restarcie komputera zalogować się na konto użytkownika i NIE uruchamiać
    aplikacji ręcznie. Sprawdzić:
    - `systemctl is-enabled jellyfishpc-source-watchdog.service` → `enabled`,
    - `journalctl -u jellyfishpc-source-watchdog -n 20` - wpis
      `[jellyfishpc-watchdog] <user>: uruchomiono bezpośrednio PID ...`
      (Wayland) albo `user service start` (X11) w ciągu kilku sekund po
      zalogowaniu,
    - `systemctl --user is-enabled jellyfishpc.service` → `enabled`,
    - ikona JellyfishPC widoczna w zasobniku (System Tray),
    - `ps -eo pid,args | grep /usr/local/share/jellyfishpc/.*main.py` -
      proces działa z `/usr/local/share/jellyfishpc`, nie ze starej kopii
      w `~/.local/lib/jellyfishpc`.
    Brak wpisu watchdoga = parser sesji nie rozpoznaje `loginctl
    list-sessions` (teraz akceptuje identyfikatory typu `c3`).
16. **Brak pętli podwójnego startu**: w logach systemd user
    (`journalctl --user -u jellyfishpc`) nie powinno być restartów co 2 s.
    Jeśli aplikacja startuje z watchdoga bezpośrednio, user unit może
    zakończyć się kodem 0 i zostać `inactive` - to poprawne
    (`RestartPreventExitStatus=0`).
17. **„Zablokuj teraz” z panelu Electrona**: otworzyć Panel Rodzica i
    kliknąć „Zablokuj teraz”. Ekran blokady ma się pojawić nad panelem
    (nie tylko toast „OK”), a panel można potem zamknąć - blokada ma
    zostać. Jeśli główna aplikacja nie działa, panel ma pokazać błąd, a
    nie „OK”. W `app_debug.log` szukać `kiosk_block ... wayfire_shortcuts_disabled`.
18. **Pauza i „Wznów”**: kliknąć „Wstrzymaj używanie” w zasobniku, potem
    „Wznów” (zielony przycisk na środku dołu) - ma wrócić do pracy.
    Spróbować też: włączyć pauzę i zablokować ekran z panelu - pauza ma
    zniknąć, a po odblokowaniu nie może zostać drugie okno pauzy.
19. **Super/Alt+Tab na Wayfire/FlowOS**: w trakcie blokady lub pauzy
    sprawdzić, że Super, Super+Tab, Alt+Tab, Ctrl+Esc, Super+Q i Super+T nie
    wychodzą z blokady (skróty Wayfire są wtedy `none`); po odblokowaniu
    muszą wrócić. Sprawdzenie bez GUI:
    `wayfire/get-config-option command/binding_start` → `<super>`, w trakcie
    blokady → `none`. Po zabiciu aplikacji w trakcie blokady (0 minut)
    skróty mają pozostać `none` - `kiosk_block.reset()` / broker wydaje
    migawkę tylko po PIN-ie albo gdy plan jest aktywny i został czas
    (`/var/lib/jellyfishpc/runtime/wayfire-bindings-<uid>.json`, 0600 root;
    wcześniejsza migawka w runtime użytkownika już nie jest używana).
20. **Blokada po szybkim restarcie (Wayfire/FlowOS)**: zabić aplikację
    w trakcie auto-blokady i uruchomić ponownie po ~0,4-0,8 s. Okno
    `Jellyfish Lock` musi być widoczne (rozmyte tło + karta PIN) i mieć
    `_NET_WM_STATE_FOCUSED`; w `app_debug.log` remap widać jako
    `kiosk.wayfire_remap` (try 1/2), a po nim `kiosk.wayfire` z
    `mapped=True, activated=True, fullscreen=True`. Bez remapu widok
    Wayfire ma `mapped=false` i nie widać blokady. Sprawdzenie bez GUI:
    IPC Wayfire `window-rules/list-views` → widok `Jellyfish Lock` musi
    mieć `mapped=true`, `activated=true`, `fullscreen=true`.
21. **Licznik „Koniec czasu” po dodaniu czasu z panelu**: ustawić profil
    na ~0,3 min, poczekać na okienko „Koniec czasu - 30s” na dole, potem
    w Panelu Rodzica (PIN) „Dodaj czas” +5 min i „Potwierdź”. Okienko
    musi zniknąć (a blokada się nie pojawić), panel ma pokazać „5 min”,
    profil `today_remaining_minutes` ~5, `today_countdown_available: true`,
    a `/var/lib/jellyfishpc/runtime/wayfire-bindings-<uid>.json` nie może
    istnieć (skróty nietknięte). W logach nie ma `kiosk_block` w tym
    momencie. Odejmowanie z panelu („Usuń minuty”) ma analogicznie
    zmniejszyć czas bez błędu.
22. **Bezpieczeństwo konta dziecka (bez sudo)**: zalogować się jako
    `dziecko` i sprawdzić:
    - `ls -la ~/.local/share/jellyfishpc` - brak `config/`, brak
      `data/profiles/`; `grep -r pin_hash ~/.local/share/jellyfishpc` nic
      nie znajduje; `find ~ -name firebase.json` nic nie znajduje.
    - `ls /var/lib/jellyfishpc` → `Permission denied`;
      `cat /var/lib/jellyfishpc/profiles/linux-<uid>.json` → `Permission
      denied` (profil jest tylko roota, `/usr/local/share/jellyfishpc` jest
      tylko do odczytu).
    - `ls -la /run/user/$(id -u)/jellyfishpc-control-$(id -u).sock` → 0600;
      wysłanie `{"cmd":"add_minutes","params":{"minutes":500}}` (bez `pin`)
      ma zwrócić `ok:false`, `PermissionError: Wymagany PIN rodzica`;
      to samo `lock_now` bez PIN-u; `screen` bez `pin` nie może dodać czasu.
    - `ipc_backend.py`: `ping`/`app.state` działają, ale
      `account.set_weekly` / `account.set_pin` / `account.lock_now` bez
      wcześniejszego `app.verify_pin` → `PermissionError: Wymagane
      odblokowanie panelu PIN-em`; po złym PIN-ie panel jest ponownie
      zablokowany.
    - `systemd-inhibit --list` → wpis `JellyfishPC` z `UID 0`, `USER root`,
      `WHAT idle`, `MODE block`; `systemctl stop jellyfishpc-inhibit.service`
      jako dziecko → odmowa (brak uprawnień). Stary user unit
      `jellyfish-no-idle.service` ma nie istnieć.
23. **Wayfire - blokada przez brokera**: w trakcie blokady (0 minut) jako
    dziecko sprawdzić, że `/var/lib/jellyfishpc/runtime/wayfire-bindings-<uid>.json`
    istnieje tylko dla roota (0600); ręczne
    `wayfire/set-config-options command/binding_terminal '<super> KEY_T'`
    (albo `wm-actions/toggle_fullscreen`) zostaje w ciągu ≤2 s nadpisane na
    `none`, a fokus wraca na okno `Jellyfish Lock`; wywołanie
    `broker_client.kiosk_restore()` bez PIN-u zwraca `forbidden`. Po wpisaniu
    PIN-u na ekranie blokady skróty wracają do oryginalnych wartości, a plik
    migawki znika. W pauzie (`Jellyfish Pause`) „Wznów” nadal działa bez PIN-u
    (gdy plan jest aktywny i został czas).
24. **Watchdog i autostart po testach**: po włączeniu
    `jellyfishpc-source-watchdog.service` i user `jellyfishpc.service`
    sprawdzić, że aplikacja wstaje po `kill -9`, że zawieszony proces
    (`kill -STOP`) zostaje wznowiony/ubity i zastąpiony, a podrobiony proces
    `python x.py /usr/local/share/jellyfishpc/main.py` nie jest uznawany za
    aplikację; `~/.config/systemd/user/jellyfishpc.service.d` i
    `~/.config/autostart/jellyfishpc.desktop` (`Hidden=true`) są usuwane przez
    watchdog/instalator.
25. **Autostart po restarcie systemu**: po restarcie sprawdzić
    `systemctl is-enabled jellyfishpc-source-watchdog.service` (enabled),
    `systemctl --user is-enabled jellyfishpc.service` (enabled),
    `ps -eo pid,args | grep jellyfishpc/main.py` (jeden proces - unit user
    albo watchdog, nie oba), a w `journalctl -b | grep jellyfishpc-autostart`
    brak błędu składni; `sh -n /usr/local/bin/jellyfishpc-autostart` → 0.
26. **Ikony z obwódką**: `python` (venv) lub test pliku: `logo.png` ma
    nieprzezroczyste białe piksele (>190 RGB) wokół czarnej meduzy, tło
    przezroczyste (rogi alfa 0), `icon.ico` ma rozmiary 16-256; w tray'u na
    ciemnym panelu meduza ma widoczną białą obwódkę; w Electronie w ciemnym
    motywie (`.logo-img` bez filtra invert) logo ma białą, a nie czarną
    obwódkę; na ekranie blokady (`invert=True`) również jest biała obwódka.
