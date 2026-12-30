# JellyfishPC - wersja Linux / Arch

To jest kopia projektu JellyfishPC przystosowana do uruchomienia na **Arch Linux**.
Wersja Windows (instalator, watchdog, broker, pywin32) pozostaje w oryginalnym
folderze i nie jest używana na Linuxie.

## Instalator pakietowy (zalecany na Archa)

To jest właściwy instalator dla Archa: `PKGBUILD` + `makepkg`, który tworzy
pakiet `.pkg.tar.zst` i instaluje go systemowo przez `pacman`.

```bash
cd arch-linux
chmod +x build_arch_package.sh
./build_arch_package.sh
jellyfishpc
```

Wymaga `base-devel` (`sudo pacman -S --needed base-devel`). Pakiet instaluje:

- `/usr/bin/jellyfishpc` - launcher z restartem po awarii,
- `/usr/bin/jellyfishpc-autostart` - helper XDG, który woli user service,
- `/usr/bin/jellyfishpc-doctor` - diagnostyka autostartu (usługi, sesja, logi),
- `/usr/share/jellyfishpc/` - kod, zasoby i `linux_watchdog.py`,
- `/usr/share/applications/jellyfishpc.desktop` - wpis w menu,
- `/etc/xdg/autostart/jellyfishpc.desktop` - autostart **dla wszystkich kont**,
- `/usr/lib/systemd/user/jellyfishpc.service` - user service z `Restart=always`,
- `/usr/lib/systemd/system/jellyfishpc-watchdog.service` - **rootowy watchdog**,
- zależności Pythona przez `pacman` (m.in. `python-pystray`, `python-pygame`,
  `python-mss`, `python-keyring`, `tk`, `xdg-utils`).

Dane per konto (limity, pozostały czas) są w `~/.local/share/jellyfishpc`.
Wspólne PIN-y i role są od teraz w `/var/lib/jellyfishpc` (root, 0700) i
obsługuje je usługa `jellyfishpc-broker.service` - dziecko nie może już
podmienić PIN-u ani nadać sobie roli rodzica, edytując pliki w swoim HOME.
Deinstalacja: `sudo pacman -Rns jellyfishpc`.

## Instalator jednoplikowy (`.pkg`)

`JellyfishSetup-FlowOSx64.pkg` to pojedynczy plik wykonywalny, odpowiednik
`JellyfishSetup-Windowsx64.exe` z Windows. Zawiera cały kod, zasoby i skrypty instalacyjne;
nie trzeba mieć obok niego katalogu źródeł ani budować pakietu.

```bash
chmod +x JellyfishSetup-FlowOSx64.pkg
./JellyfishSetup-FlowOSx64.pkg
# albo bez pytania o potwierdzenie:
./JellyfishSetup-FlowOSx64.pkg --yes
```

Instalator sam podniesie uprawnienia (`sudo`/`doas`/`run0`/`pkexec`) i przez
`pacman` doinstaluje zależności systemowe. Instaluje ten sam układ co pakiet:
`/usr/share/jellyfishpc`, `/usr/bin/jellyfishpc`, wpisy menu/autostart oraz
usługi systemd z rootowym watchdogiem. Dane użytkownika w
`~/.local/share/jellyfishpc` pozostają nietknięte.

Updater sprawdza wydania GitHub pod kątem `JellyfishSetup-FlowOSx64.pkg`
oraz starszych nazw `JellyfishSetup-FlowOSx64.run` / `JellyfishSetup-Arch.run`,
weryfikuje SHA-256 payloadu
i uruchamia aktualizację przez `pkexec`, `run0` albo `sudo -n`.

Plik buduje się z tego katalogu:

```bash
./build_arch_installer.sh
# wynik: dist-arch/JellyfishSetup-FlowOSx64.pkg
```

## AUR - status

**Nie ma jeszcze publikacji w AUR.** `PKGBUILD` w `arch-linux/` jest lokalny
(i używa lokalnego tarballa źródeł), więc nie da się go wgrać do AUR bez
publicznego adresu źródeł. AUR nie hostuje paczek binarnych ani tarballi
builda - wymaga `PKGBUILD` + `.SRCINFO` i publicznego źródła (np. tagu
GitHub/GitLab).

Aby powstało `yay -S jellyfishpc`, potrzebne są:

1. publiczne repo źródeł z tagiem `v1.2.7`,
2. konto AUR + klucz SSH,
3. `PKGBUILD` z `source=(".../v$pkgver.tar.gz")` i prawdziwym `sha256sums`,
4. `.SRCINFO` i push do `ssh://aur@aur.archlinux.org/jellyfishpc.git`.

Bez publicznego URL-a i konta AUR nie mogę tego opublikować. Lokalny
odpowiednik to `./build_arch_package.sh` - buduje i instaluje ten sam pakiet
przez `pacman`, tylko z lokalnego źródła.

## Root watchdog (systemd)

Pakiet włącza `jellyfishpc-watchdog.service` w `post_install`; `install_arch.sh`
dla instalacji ze źródeł instaluje analogiczną usługę
`jellyfishpc-source-watchdog.service`. Działa ona jako root, startuje razem z
systemem (`multi-user.target`) i co sekundę sprawdza aktywne sesje graficzne
przez `loginctl`. Dla każdego zwykłego użytkownika (UID 1000-59999):

1. sprawdza, czy działa proces `jellyfishpc/main.py`,
2. w sesji **X11** uruchamia user service `jellyfishpc.service`,
3. w sesji **Wayland** (np. KDE Plasma 6) uruchamia `/usr/bin/jellyfishpc`
   bezpośrednio w env sesji, bo user service nie ma `DISPLAY` XWaylandu;
   czeka też na `plasmashell`, żeby ikona AppIndicator trafiła do panelu,
4. jeśli user service jest zatrzymany, zamaskowany albo nie wstaje -
   uruchamia `/usr/bin/jellyfishpc` bezpośrednio jako użytkownika sesji,
5. user service ma `Restart=always`; rootowy watchdog podnosi proces ponownie,
   gdy dziecko zabije aplikację albo zatrzyma usługę.

Konfiguracja opcjonalna:

```bash
sudo mkdir -p /etc/jellyfishpc
sudo cp /etc/jellyfishpc/watchdog.conf.example /etc/jellyfishpc/watchdog.conf
sudo nano /etc/jellyfishpc/watchdog.conf
```

```ini
USERS=ala bob
RETRY_SECONDS=8
TICK_SECONDS=1
WAYLAND=1
```

Pusta lista `USERS` oznacza wszystkich zwykłych użytkowników. Po zmianie:

```bash
sudo systemctl restart jellyfishpc-watchdog.service
systemctl status jellyfishpc-watchdog.service
journalctl -u jellyfishpc-watchdog.service -f
```

Diagnostyka bez zabijania aplikacji:

```bash
sudo /usr/bin/python3 /usr/share/jellyfishpc/linux_watchdog.py --once --dry-run
systemctl --user status jellyfishpc.service
journalctl --user -u jellyfishpc.service -n 50
```

Wyłączenie rootowego watchdoga:

```bash
sudo systemctl disable --now jellyfishpc-watchdog.service
```

**To nadal nie jest pełny Windowsowy watchdog 1:1:** wspólne PIN-y i role są
już chronione przez rootowy broker, ale pliki profilu (limity/czas) nadal
leżą w `HOME` użytkownika. Konto dziecka nadal musi być zwykłym kontem
**bez** grup `wheel`/`sudo`.

### KDE Plasma 6 / Wayland

Sprawdzone na KDE Plasma 6.8 z XWaylandem: watchdog uruchamia aplikację
bezpośrednio w env sesji, wymusza backend `PYSTRAY_BACKEND=appindicator`
i czeka na `plasmashell`. Dzięki temu ikona jest w panelu KDE jako
StatusNotifierItem, a pystray nie próbuje używać backendu GTK, który na
Waylandzie czeka na `org.freedesktop.Notifications` i kończy się timeoutem.
Tk nadal działa przez XWayland (`DISPLAY=:N`), więc czysty Wayland bez
XWaylandu nie jest obsługiwany.

## Konto dziecka (opcjonalna pomoc)

W folderze źródeł jest skrypt, który tworzy zwykłe konto bez `wheel`/`sudo`:

```bash
sudo ./setup_child_account.sh
```

Skrypt jest interaktywny (nazwa + hasło). Po utworzeniu zaloguj się na konto
dziecka i skonfiguruj jego profil. Autostart i rootowy watchdog uruchomią
aplikację po zalogowaniu.

## Sesja kioskowa (opcjonalna)

Pakiet instaluje wpis sesji `JellyfishPC Kiosk` (sway), ale **nie włącza go**
ani nie konfiguruje autologinu. Do pełnego kiosku doinstaluj:

```bash
sudo pacman -S sway xorg-xwayland
```

Następnie wybierz sesję `JellyfishPC Kiosk` w menedżerze logowania (albo
ustaw autologin na konto dziecka w SDDM/GDM/LightDM). Sway uruchamia
`/usr/bin/jellyfishpc` jako jedyną aplikację i włącza XWayland (Tk nie ma
natywnego backendu Wayland). Konfiguracja nie ma paska, terminala ani
domyślnych skrótów, więc Super/Alt+Tab nie przełączają na pulpit. To jest
opcjonalne; na Waylandzie tray może nie mieć panelu (brak waybara), ale
blokada czasu i ekran blokady działają.

Profile (limity/czas) są per konto w `~/.local/share/jellyfishpc`, a wspólne
PIN-y i role w `/var/lib/jellyfishpc` (root). Pierwszą konfigurację wykonaj
z konta, które uruchomiło instalator (jest zapisane jako zaufany rodzic), albo
z konta administratora (`wheel`/`sudo`) - zapis ról i pierwszego PIN-u idzie
przez rootowy broker. Panel Rodzica na koncie rodzica widzi profile dzieci,
gdy aplikacja ma do nich prawo odczytu - na Linuksie każde konto ma własny
katalog, więc pełna zdalna administracja nadal najlepiej działa przez Appwrite.

## Szybki start ze źródeł

```bash
cd arch-linux
chmod +x install_arch.sh run_linux.sh build_linux.sh
./install_arch.sh
jellyfishpc
```

`install_arch.sh`:

1. doinstalowuje przez `pacman` tylko `python`, `python-pip`,
   `python-pygame`, `tk` i `xdg-utils` (reszta bibliotek Pythona idzie do
   izolowanego `.venv`),
2. tworzy lokalne `.venv` (do pracy nad źródłami) i instaluje
   `requirements-linux.txt`,
3. kopiuje aplikację do **root-owned** `/usr/local/share/jellyfishpc` i
   tworzy tam root-owned `.venv`; uruchamiany jest kod z tej kopii, nie ze
   źródeł użytkownika,
4. instaluje `/usr/local/bin/jellyfishpc`, systemowy wpis w menu i autostart
   `/etc/xdg/autostart/jellyfishpc.desktop`.

Dzięki temu konto dziecka nie może usunąć ani podmienić kodu aplikacji,
usługi ani autostartu systemowego. Usunięcie wymaga roota, np.
`sudo rm -rf /usr/local/share/jellyfishpc /usr/local/bin/jellyfishpc` oraz
ewentualnego wyłączenia usług przez `sudo systemctl`.

Instalator działa też na dystrybucjach opartych na Archu (Manjaro,
EndeavourOS, CachyOS, Garuda, Arco, Artix itd.). Sam wykrywa `sudo`,
`doas`, `run0` albo `pkexec`; nie zakłada konkretnego menedżera pulpitu.

Dane aplikacji:

```
~/.local/share/jellyfishpc/          # profil, limity, logi, sekrety Appwrite (0600)
/usr/local/share/jellyfishpc/        # kod i venv instalacji źródłowej (root)
/var/lib/jellyfishpc/config/         # wspólny PIN i role (root 0700, tylko broker)
/run/jellyfishpc/broker.sock         # gniazdo brokera
```

Katalog profilu możesz zmienić zmienną `JELLYFISHPC_DATA_ROOT`; wspólne dane
chroni `JELLYFISHPC_SHARED_ROOT` (domyślnie `/var/lib/jellyfishpc`).

## Co działa

- Panel Rodzica (Tkinter), PIN, limity, ciekawostki, licencje.
- Ekran blokady z PIN-em, przyciskiem zasilania i ciekawostkami.
- **Blokada pojawia się natychmiast**: zrzut pulpitu powstaje wprawdzie
  przed pokazaniem okna (inaczej sfotografowalibyśmy już sam ekran blokady),
  ale kosztowne rozmycie (4K) liczy się w wątku `LockBackground` już po
  pokazaniu okna. Okno startuje z awaryjnym tłem wodnym, a rozmyty pulpit
  dochodzi chwilę później.
- **Zrzut ekranu tła** na Linuxie próbuje po kolei narzędzi pulpitu:
  Spectacle (KDE, przez KWin), `grim` (wlroots), `gnome-screenshot`, `scrot`,
  ImageMagick `import` - i dopiero na końcu `mss`/`ImageGrab` (na Waylandzie
  widzą tylko XWayland, czyli czarny obraz). Każdy wynik jest sprawdzany:
  jednolity/czarny obraz jest odrzucany, a zamiast niego widać tło wodne.
  Współrzędne monitorów są przeliczane z pikseli logicznych na fizyczne, więc
  przy skalowaniu 125/150/200% (KDE Wayland) tło nie jest przesunięte.
- **Dźwięki powiadomień i odliczania**: najpierw `pygame.mixer` (sterowniki
  SDL2 dobierane per platforma), a gdy nie odtworzy pliku - systemowy
  odtwarzacz (`pw-play`, `paplay`, `ffplay`, `mpv`, `mpg123`, `aplay`) i na
  końcu generowany sygnał WAV. Ostrzeżenia 15/2 min grają `warn.mp3`,
  odliczanie 30→0 - `dzwonek.mp3`. Wcześniej fallback kończył się na
  `winsound`, którego na Linuxie nie ma, więc oba były nieme.
- **Wielomonitorowość**: każdy monitor dostaje własne pełnoekranowe okno
  (główne z PIN-em, pozostałe z rozmytym tłem), a lista wyjść pochodzi
  z `kscreen-doctor` (KDE) lub `xrandr --query` (pozostałe pulpity X11).
- Konta Linux są odczytywane z `/etc/passwd` (UID 1000-59999); „administrator”
  to UID 0, członkostwo `wheel`/`sudo`/`admin` albo działająca reguła sudoers
  (sprawdzana przez `sudo -n -l -U`, bez pytania o hasło). Usuwanie uprawnień
  grupowych działa przez `pkexec` + `gpasswd` (polkit); wpis w `/etc/sudoers`
  lub `/etc/sudoers.d` trzeba usunąć ręcznie (`sudo visudo`), bo samo
  `gpasswd` go nie usuwa. Konto z pozostałym sudo nie może być dzieckiem.
- **Ochrona PIN-u i ról**: `jellyfishpc-broker.service` działa jako root,
  trzyma `global_settings.json` i `accounts.json` w `/var/lib/jellyfishpc`
  i nie zwraca hasha PIN-u aplikacji. Dziecko nie może zmienić roli ani
  ustawić PIN-u, edytując pliki w swoim HOME.
- **Aktywna sesja**: przy Szybkim przełączaniu użytkowników timer sprawdza
  przez `loginctl`, czy sesja jest aktywna; nieaktywne sesje nie naliczają
  czasu.
- Autostart przez `/etc/xdg/autostart` **oraz** usługę systemową. Zarówno
  `install_arch.sh`, jak i pakiet instalują systemowy wpis dla wszystkich
  kont; konto dziecka nie może go usunąć. Dodatkowo `install_arch.sh`
  instaluje i włącza `jellyfishpc-source-watchdog.service`, więc watchdog
  startuje przy boocie i podnosi aplikację po pojawieniu się sesji
  graficznej. Pakiet z `PKGBUILD` robi to samo przez
  `jellyfishpc-watchdog.service` i `/etc/xdg/autostart`.
- **Watchdog użytkownika**: `run_linux.sh` i launcher pakietu uruchamiają
  aplikację w pętli - po awarii (kod wyjścia != 0) restartują ją po 2 s.
  Wyłączenie: `JELLYFISHPC_WATCHDOG=0`. To nie jest pełny watchdog Windows
  (patrz ograniczenia niżej).

## Arch i pochodne - pulpity i autostart

- **Trzy niezależne mechanizmy** (im więcej, tym pewniej):
  1. **root watchdog** (`jellyfishpc-source-watchdog.service`, źródła) -
     startuje razem z systemem (`multi-user.target`) i podnosi aplikację,
     gdy tylko pojawi się sesja graficzna użytkownika; restartuje po
     zabiciu. To jest „autostart z systemem”.
  2. **user service** (`/usr/lib/systemd/user/jellyfishpc.service`) z
     `Restart=always` - startuje w sesji (`WantedBy=default.target`, bo KDE
     nie zawsze aktywuje `graphical-session.target`), pilnuje procesu GUI.
     `ExecStart` idzie przez `run_linux.sh`/`jellyfishpc`, a nie przez
     `main.py`, żeby skrypt zdążył wykryć `DISPLAY` i Xauthority.
  3. **wpis XDG** (`/etc/xdg/autostart/jellyfishpc.desktop`) - woła
     `jellyfishpc-autostart`, który najpierw próbuje user service, a gdy
     systemd nie jest dostępny, uruchamia launcher.
- **Diagnostyka**: `jellyfishpc-doctor` wypisuje stan każdego z tych
  mechanizmów, sesję (`DISPLAY`, Wayland), proces aplikacji i ostatnie
  logi. Każdy wiersz ma `[OK]`/`[BŁĄD]`. To pierwsze polecenie do
  uruchomienia, gdy „autostart nie działa” (`sudo jellyfishpc-doctor`
  pokazuje też usługi systemowe).
- **Brak `DISPLAY` przy starcie**: na Waylandzie wpis autostartu potrafi
  wystartować, zanim sesja ma `DISPLAY`/`XAUTHORITY`. `run_linux.sh`
  (źródła) i `jellyfishpc` (pakiet) szukają wtedy gniazda `X11`
  (`/tmp/.X11-unix/X*`) i pliku Xauthority (m.in.
  `/run/user/<uid>/xauth_*`, tak trzyma go KDE) i dopiero po ~20 s
  rezygnują z czytelnym komunikatem. Wcześniej kończyły się kodem 1
  (albo pętlą `TclError`) i wyglądało to jak brak autostartu.
- **Manjaro, EndeavourOS, CachyOS, Garuda, Arco, Artix** i inne pochodne
  używają `pacman`, więc instalator działa bez zmian. Na Artix (OpenRC)
  nie ma `loginctl`; blokada i tak się pokaże, bo okno blokady jest
  niezależne od systemd (blokowanie sesji przez `loginctl` jest tylko
  dodatkiem, z fallbackiem `xdg-screensaver`).
- **Autostart** korzysta ze standardu XDG (`/etc/xdg/autostart`), więc
  działa na pełnych pulpitach: GNOME, KDE Plasma, XFCE, LXQt, Cinnamon,
  MATE, Budgie, Deepin, Pantheon i pochodnych. Jeśli pulpit ma własny
  menedżer autostartu i nie czyta XDG, dodaj `jellyfishpc` (pakiet) albo
  `run_linux.sh` (źródła) ręcznie w ustawieniach „Aplikacje startowe”.
- **Gołe menedżery okien** (i3, bspwm, Openbox, Awesome, Qtile, dwm) nie
  czytają XDG, więc autostart trzeba wpisać w ich konfiguracji. Przykłady:

  ```text
  i3:        exec --no-startup-id jellyfishpc
  bspwm:     jellyfishpc &
  Openbox:   jellyfishpc &
  Awesome:   awful.spawn.once("jellyfishpc")
  Hyprland:  exec-once = jellyfishpc
  Sway:      exec jellyfishpc
  X11 ogólnie: dopisz "jellyfishpc &" do ~/.xprofile
  ```

  Launcher ma pętlę restartu i pojedynczą instancję, więc powtórny wpis nie
  uruchomi drugiej kopii. Ikona w zasobniku wymaga jednak paska z obsługą
  tray/AppIndicator (np. `trayer`, `stalonetray`, `waybar`); bez niego
  aplikacja działa i blokuje czas, ale Panel Rodzica może być niedostępny
  z ikony.
- **Wayland**: Manjaro/Garuda KDE oraz GNOME często domyślnie uruchamiają
  sesję Wayland. Dla pewnego działania Tk, `pystray` i zrzutu ekranu wybierz
  przy logowaniu sesję **X11** („Plasma (X11)”, „GNOME on Xorg”). Na
  XWayland aplikacja zwykle wystartuje, ale ikona w zasobniku i zrzut ekranu
  mogą być zawodne.
- **Własne pulpit** (np. zmodyfikowane KDE/XFCE w Garuda/Manjaro) nie
  zmienia zasady: jeśli uruchamia aplikacje z XDG autostart, wpis zadziała.
  Nie ma tu zależności od konkretnego DE ani od systemd.
- **Podsumowanie**: na pełnym DE (Manjaro XFCE/KDE/GNOME, EndeavourOS,
  CachyOS, Garuda KDE/GNOME, RebornOS, Arco z XFCE) - działa bez zmian.
  Na gołym WM/kompozytorze - aplikacja działa, ale autostart, tray i blokada
  skrótów wymagają ręcznej konfiguracji; Wayland nadal jest „best effort”.

## Czego nie ma (świadome ograniczenia)

- **Broker na Linuxie** obsługuje wspólne dane (PIN, role, ustawienia
  globalne) przez gniazdo Unix i `broker_core.py`. Nie obsługuje Appwrite:
  aplikacja ma własną sesję Appwrite w trybie `direct` (plik 0600), bo na
  Linuksie nie ma DPAPI/tokenu SYSTEM. Oznacza to, że sekrety Appwrite są
  chronione prawami pliku, a nie sprzętowym kluczem konta - ale nie leżą
  już w katalogu wspólnym dla wszystkich kont.
- **Watchdog Linux ≠ Watchdog Windows 1:1.** Mamy rootowy
  `jellyfishpc-watchdog.service` + user service z restartem, ale proces GUI
  nadal należy do użytkownika i ten może go zabić (rootowy watchdog go
  podniesie). Wspólne PIN-y/role są chronione przez brokera, ale pliki
  profilu (limity/czas) są nadal w `HOME` i ich ręczna edycja przez dziecko
  jest możliwa. Pełna izolacja wymaga osobnego konta aplikacji i sesji
  kioskowej - rootowy watchdog jest protection best-effort, nie piaskownicą.
- **Globalna blokada klawisza Super / Alt+Tab**: na KDE Plasma (X11 i
  Wayland) ekran blokady i pauzy są oknami, które KWin traktuje jak blokadę:
  `kwin_kiosk.py` wysyła przez D-Bus skrypt ustawiający `skipTaskbar`,
  `skipSwitcher`, `noBorder`, `keepAbove`, pełny ekran i aktywację okna
  (caption `Jellyfish Lock` / `Jellyfish Pause`). Dodatkowo wyłączamy
  globalne skróty pulpitu (`org.kde.KGlobalAccel.blockGlobalShortcuts`),
  tak jak robią to gry i ekrany blokady - bez roota i bez edycji plików
  konfiguracyjnych; skróty wracają automatycznie po odblokowaniu (także po
  zabiciu aplikacji, bo `main.py` przy starcie je przywraca). Poza KDE na
  X11 zostaje `overrideredirect` + `grab_set_global`, a na GNOME/Sway -
  pełnoekranowe okno. Gwarantowany pełny kiosk (bez paska, bez żadnych
  skrótów) to nadal dedykowana sesja - instalator dodaje
  `JellyfishPC Kiosk` (sway + XWayland).
- **Zdejmowanie uprawnień administratora** kont dzieci jest wyłączone
  (na Linuxie wymagałoby to integracji z `sudo`/`usermod`, co jest poza
  zakresem tej wersji). Przycisk w kreatorze zwróci komunikat, że operacja
  jest dostępna tylko na Windows. Dlatego konto dziecka na Archu powinno
  być zwykłym kontem **bez** grupy `wheel`/`sudo` - inaczej kreator będzie
  ostrzegał i nie przejdzie dalej.
- **Wielomonitorowość** na Linuxie: każdy monitor jest zasłaniany osobnym
  oknem (okno z PIN-em + tła), o ile system potrafi podać listę wyjść
  (`kscreen-doctor` lub `xrandr`). Gdy nie potrafi, zostaje jeden ekran Tk.
- **Wayland**: Tk, `pystray` i zrzut ekranu działają stabilnie na X11/XWayland
  (zrzut: `grim`/Spectacle/`gnome-screenshot`). Na czystym Waylandzie wybierz
  sesję `JellyfishPC Kiosk` (sway włącza XWayland); bez XWaylanda Tk w ogóle
  nie wystartuje. Ikona w zasobniku może się nie pojawić, jeśli nie ma paska
  obsługującego StatusNotifier. Blokada skrótów na Waylandzie jest
  best-effort: okno dostaje pełny ekran i fokus, a skróty KDE wyłącza
  `blockGlobalShortcuts`; klawisze obsługiwane bezpośrednio przez kompozytor
  (część Meta) mogą zadziałać - pewny kiosk daje osobna sesja.
- Instalator `JellyfishSetup-Windowsx64.exe`, `unins000.exe` i pliki `.exe`/`.bat` są
  artefaktami Windows - nie uruchamiaj ich na Linuxie.

## Ikona w zasobniku

W wersji źródłowej wymagane są `python-pystray` i `python-xlib` (instalowane
przez `install_arch.sh`). Pakiet `PKGBUILD` zależy od systemowego
`python-pystray`, który ciągnie `libappindicator-gtk3` i `python-gobject` -
dzięki temu ikona działa lepiej na KDE/GNOME niż goły backend XEmbed.
Na Waylandzie nadal wybieraj sesję X11.

## Budowa binarki (opcjonalnie)

```bash
./build_linux.sh
./dist-linux/JellyfishPC/JellyfishPC
```

## Diagnostyka

Log aplikacji: `~/.local/share/jellyfishpc/logs/app_debug.log`
(oraz `app_debug.log` w folderze projektu).
Log restartów lokalnego launcha: `~/.local/share/jellyfishpc/logs/watchdog.log`.
Log rootowego watchdoga: `journalctl -u jellyfishpc-watchdog.service`.
Log user service: `journalctl --user -u jellyfishpc.service`.
