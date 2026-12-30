#!/usr/bin/env bash
# JellyfishPC - instalacja na Arch Linux (źródła + lokalne venv).
#
# Nie wymaga roota do działania aplikacji. Root potrzebny jest tylko do
# doinstalowania pakietów systemowych (python, pip, tk, xdg-utils).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
INVOKER_UID="$(id -u)"

# Konto, które NAPRAWDĘ uruchomiło instalator. Przy `sudo ./install_arch.sh`
# `id -u` zwraca 0 (root) - wcześniej 0 trafiało do trusted_uid, a warunek
# `INVOKER_UID -ne 0` pomijał `systemctl --user enable jellyfishpc.service`,
# więc user unit nigdy nie był włączony dla właściwego konta i autostart
# w sesji nie startował. Bierzemy konto z SUDO_USER / doas / pkexec.
if [ "$(id -u)" -eq 0 ]; then
    _invoker="${SUDO_USER:-${DOAS_USER:-}}"
    if [ -z "$_invoker" ] && [ -n "${PKEXEC_UID:-}" ]; then
        _invoker="$PKEXEC_UID"
    fi
    if [ -n "$_invoker" ]; then
        case "$_invoker" in
            *[!0-9]*) INVOKER_UID="$(id -u "$_invoker" 2>/dev/null || echo 0)" ;;
            *)        INVOKER_UID="$_invoker" ;;
        esac
    fi
fi
if [ "${INVOKER_UID:-0}" -eq 0 ] && command -v logname >/dev/null 2>&1; then
    # Ostatnia deska ratunku: konto zalogowane na tej konsoli (np. run0).
    _login="$(logname 2>/dev/null || true)"
    if [ -n "$_login" ]; then
        INVOKER_UID="$(id -u "$_login" 2>/dev/null || echo 0)"
    fi
fi
if [ "${INVOKER_UID:-0}" -eq 0 ]; then
    echo "UWAGA: nie da się ustalić Twojego konta (uruchom bez sudo: ./install_arch.sh" >&2
    echo "       albo przez sudo ./install_arch.sh, nie z sesji roota)." >&2
fi
INVOKER_USER="$(id -un "$INVOKER_UID" 2>/dev/null || true)"
INVOKER_HOME=""
if [ "${INVOKER_UID:-0}" -ne 0 ]; then
    INVOKER_HOME="$(getent passwd "$INVOKER_UID" 2>/dev/null | cut -d: -f6 || true)"
fi
[ -n "$INVOKER_HOME" ] || INVOKER_HOME="${HOME:-}"

# Czyszczenie plików w HOME wykonujemy jako właściciel konta (gdy instalator
# działa przez sudo), żeby dziecko nie mogło podstawić symlinku w katalogu
# i skłonić roota do usunięcia czegoś poza HOME.
_as_invoker() {
    if [ "$(id -u)" -eq 0 ] && [ -n "${INVOKER_USER:-}" ] && command -v runuser >/dev/null 2>&1; then
        runuser -u "$INVOKER_USER" -- "$@"
    else
        "$@"
    fi
}

if ! command -v pacman >/dev/null 2>&1; then
    echo "Ten skrypt jest przeznaczony dla Arch Linux (brak pacman)." >&2
    exit 1
fi

# Arch i pochodne (Manjaro, EndeavourOS, CachyOS, Garuda, Arco, Artix...)
# mają pacman. Sudo bywa zastąpione przez doas/run0 - wykrywamy to.
if [ "$(id -u)" -eq 0 ]; then
    SUDO=()
elif command -v sudo >/dev/null 2>&1; then
    SUDO=(sudo)
elif command -v doas >/dev/null 2>&1; then
    SUDO=(doas)
elif command -v run0 >/dev/null 2>&1; then
    SUDO=(run0)
elif command -v pkexec >/dev/null 2>&1; then
    SUDO=(pkexec)
else
    echo "Brak sudo/doas/run0/pkexec - doinstaluj pakiety systemowe ręcznie." >&2
    exit 1
fi

echo "==> Pakiety systemowe (Arch i pochodne)"
# Tylko to, czego nie da się (albo nie warto) instalować przez pip:
# interpreter, pip, Tk oraz xdg-open. Reszta idzie do lokalnego .venv,
# dzięki czemu nazwy pakietów nie zależą od konkretnej dystrybucji.
"${SUDO[@]}" pacman -S --needed --noconfirm python python-pip python-pygame tk xdg-utils electron

# Tło ekranu blokady/pauzy to zrzut pulpitu. Na KDE Wayland jedynym
# narzędziem, które naprawdę go widzi, jest Spectacle (KWin nie udostępnia
# zrzutu przez X11 ani wlr-screencopy). Bez tego tło zostaje gradientem,
# więc doinstalowujemy go tylko na KDE, gdzie i tak jest częścią ekosystemu.
_desktop_upper="$(printf '%s' "${XDG_CURRENT_DESKTOP:-}" | tr '[:lower:]' '[:upper:]')"
_is_kde=0
case "$_desktop_upper" in *KDE*|*PLASMA*) _is_kde=1 ;; esac
if [ -n "${KDE_FULL_SESSION:-}" ]; then _is_kde=1; fi
if [ "$_is_kde" -eq 1 ] && ! command -v spectacle >/dev/null 2>&1; then
    echo "==> KDE: doinstalowuję spectacle (zrzut tła blokady)"
    "${SUDO[@]}" pacman -S --needed --noconfirm spectacle || \
        echo "    (nie udało się - tło blokady będzie gradientem)"
fi

echo "==> Środowisko Pythona w $ROOT/.venv"
if [ ! -x "$ROOT/.venv/bin/python" ]; then
    python -m venv --system-site-packages "$ROOT/.venv"
else
    python -m venv --upgrade --system-site-packages "$ROOT/.venv"
fi
"$ROOT/.venv/bin/python" -m pip install --upgrade pip
"$ROOT/.venv/bin/pip" install -r "$ROOT/requirements-linux.txt"

chmod +x "$ROOT/run_linux.sh"

# Instalacja ze źródeł NIE może uruchamiać kodu z katalogu użytkownika:
# dziecko mogłoby usunąć albo podmienić źródła i wyłączyć aplikację.
# Dlatego tworzymy root-owned kopię aplikacji i jej venv w /usr/local.
INSTALL_DIR="/usr/local/share/jellyfishpc"
LAUNCHER="/usr/local/bin/jellyfishpc"
echo "==> Systemowa kopia aplikacji w $INSTALL_DIR"
"${SUDO[@]}" rm -rf "$INSTALL_DIR"
"${SUDO[@]}" install -d -m 755 "$INSTALL_DIR"
"${SUDO[@]}" cp -a "$ROOT/assets" "$ROOT"/*.py \
    "$ROOT/requirements-linux.txt" "$ROOT/README_LINUX.md" \
    "$ROOT/run_linux.sh" "$INSTALL_DIR/"
"${SUDO[@]}" install -d -m 755 "$INSTALL_DIR/electron"
"${SUDO[@]}" cp -a "$ROOT/electron/main.js" "$ROOT/electron/preload.js" "$ROOT/electron/lock.html" "$ROOT/electron/renderer" "$ROOT/electron/assets" "$INSTALL_DIR/electron/"

echo "==> Środowisko Pythona w $INSTALL_DIR/.venv"
"${SUDO[@]}" python -m venv --system-site-packages "$INSTALL_DIR/.venv"
"${SUDO[@]}" "$INSTALL_DIR/.venv/bin/python" -m pip install --upgrade pip
"${SUDO[@]}" "$INSTALL_DIR/.venv/bin/pip" install -r "$INSTALL_DIR/requirements-linux.txt"

# Bez go-w dziecko mogłoby dopisać/zamienić plik w kopii systemowej, gdy
# źródła miały tryb group/other-writable.
"${SUDO[@]}" chown -R -h root:root "$INSTALL_DIR"
"${SUDO[@]}" chmod -R u+rwX,go+rX,go-w "$INSTALL_DIR"
# systemd uruchamia ten plik bezpośrednio (ExecStart user unitu), więc bit
# +x musi być ustawiony nawet gdy źródłowa kopia go nie miała.
"${SUDO[@]}" chmod 755 "$INSTALL_DIR/run_linux.sh"

LAUNCHER_TMP="$(mktemp)"
cat > "$LAUNCHER_TMP" <<EOF
#!/bin/sh
exec "$INSTALL_DIR/run_linux.sh" "\$@"
EOF
"${SUDO[@]}" install -Dm755 "$LAUNCHER_TMP" "$LAUNCHER"
rm -f "$LAUNCHER_TMP"

# Diagnostyka autostartu - jeden polecenie pokazuje, który mechanizm nie
# działa (usługa, wpis XDG, DISPLAY, proces, logi).
"${SUDO[@]}" install -Dm755 "$ROOT/jellyfishpc_doctor.sh" \
    /usr/local/bin/jellyfishpc-doctor

echo "==> Wpis w menu aplikacji i autostart systemowy"
# Helper autostartu: woli user service (Restart=always), a gdy systemd user
# nie jest dostępny - uruchamia zwykły launcher. Bez tego wpis XDG startował
# aplikację bez restartu i bez czekania na gotowość pulpitu.
AUTOSTART_HELPER="/usr/local/bin/jellyfishpc-autostart"
HELPER_TMP="$(mktemp)"
cat > "$HELPER_TMP" <<EOF
#!/bin/sh
# Wygenerowane przez install_arch.sh - nie edytuj (aktualizuje instalator).
set -u
if command -v systemctl >/dev/null 2>&1 &&
   systemctl --user cat jellyfishpc.service >/dev/null 2>&1; then
    systemctl --user start --no-block jellyfishpc.service >/dev/null 2>&1 || true
    i=0
    while [ "\$i" -lt 10 ]; do
        sleep 0.5
        if systemctl --user is-active --quiet jellyfishpc.service; then
            exit 0
        fi
        i=\$((i + 1))
    done
fi
exec "$LAUNCHER"
EOF
"${SUDO[@]}" install -Dm755 "$HELPER_TMP" "$AUTOSTART_HELPER"
rm -f "$HELPER_TMP"

DESKTOP_TMP="$(mktemp)"
cat > "$DESKTOP_TMP" <<EOF
[Desktop Entry]
Type=Application
Name=Jellyfish Parental Controls
Comment=Kontrola rodzicielska Jellyfish (Linux)
Exec=$AUTOSTART_HELPER
TryExec=$AUTOSTART_HELPER
Icon=$INSTALL_DIR/assets/logo.png
Terminal=false
Categories=System;Security;
StartupNotify=false
StartupWMClass=jellyfish
X-GNOME-Autostart-enabled=true
X-GNOME-Autostart-Phase=Applications
X-GNOME-Autostart-Delay=2
X-KDE-autostart-after=panel
X-KDE-autostart-phase=2
Hidden=false
EOF
"${SUDO[@]}" install -Dm644 "$DESKTOP_TMP" /usr/share/applications/jellyfishpc.desktop
"${SUDO[@]}" install -Dm644 "$DESKTOP_TMP" /etc/xdg/autostart/jellyfishpc.desktop
rm -f "$DESKTOP_TMP"
# Stare wpisy użytkownika wskazywały na źródła; systemowe je zastępują.
if [ -n "$INVOKER_HOME" ]; then
    _as_invoker rm -f "$INVOKER_HOME/.local/share/applications/jellyfishpc.desktop" \
        "$INVOKER_HOME/.config/autostart/jellyfishpc.desktop"
    # Drop-in / maska user unitu utworzone przez dziecko (np. ExecStart=/bin/true
    # albo `systemctl --user mask`) blokowały autostart i restart aplikacji.
    _as_invoker rm -rf "$INVOKER_HOME/.config/systemd/user/jellyfishpc.service.d"
    _as_invoker rm -f "$INVOKER_HOME/.config/systemd/user/jellyfishpc.service"
fi
rm -f "$HOME/.local/share/applications/jellyfishpc.desktop" \
      "$HOME/.config/autostart/jellyfishpc.desktop"

# Autostart XDG działa dopiero po zalogowaniu. Dodatkowo instalujemy
# rootowy watchdog jako usługę systemową: startuje ona razem z systemem
# (multi-user.target), a aplikację podnosi od razu, gdy pojawi się sesja
# graficzna użytkownika - bez ręcznego uruchamiania po każdym logowaniu.
if command -v systemctl >/dev/null 2>&1; then
    echo "==> Usługa systemowa (start watchdoga przy boocie)"
    BROKER_DIR="/usr/local/lib/jellyfishpc-broker"
    "${SUDO[@]}" install -d -m 755 "$BROKER_DIR"
    # Konto, które uruchomiło instalator, jest zaufanym rodzicem przy
    # pierwszej konfiguracji (może nie mieć wheel/sudo). Plik jest root 0600.
    "${SUDO[@]}" install -d -m 700 /var/lib/jellyfishpc
    TRUST_TMP="$(mktemp)"
    printf '%s\n' "$INVOKER_UID" > "$TRUST_TMP"
    "${SUDO[@]}" install -m 600 "$TRUST_TMP" /var/lib/jellyfishpc/trusted_uid
    rm -f "$TRUST_TMP"
    for _f in linux_broker.py broker_core.py pin_hash.py appwrite_schema.py; do
        "${SUDO[@]}" install -m 644 "$ROOT/$_f" "$BROKER_DIR/$_f"
    done
    BROKER_UNIT_TMP="$(mktemp)"
    cat > "$BROKER_UNIT_TMP" <<EOF
[Unit]
Description=JellyfishPC shared-settings broker
After=local-fs.target

[Service]
Type=simple
ExecStart=/usr/bin/python3 $BROKER_DIR/linux_broker.py
Restart=always
RestartSec=1
User=root
RuntimeDirectory=jellyfishpc
RuntimeDirectoryMode=0755
StateDirectory=jellyfishpc
StateDirectoryMode=0700
NoNewPrivileges=yes
PrivateTmp=yes

[Install]
WantedBy=multi-user.target
EOF
    "${SUDO[@]}" install -m 644 "$BROKER_UNIT_TMP" /etc/systemd/system/jellyfishpc-broker.service
    rm -f "$BROKER_UNIT_TMP"
    WATCHDOG_DIR="/usr/local/lib/jellyfishpc-source"
    WATCHDOG_UNIT="jellyfishpc-source-watchdog.service"
    "${SUDO[@]}" install -d -m 755 "$WATCHDOG_DIR"
    "${SUDO[@]}" install -m 755 "$ROOT/linux_watchdog.py" "$WATCHDOG_DIR/linux_watchdog.py"
    UNIT_TMP="$(mktemp)"
    cat > "$UNIT_TMP" <<EOF
[Unit]
Description=JellyfishPC source root watchdog
After=systemd-user-sessions.service jellyfishpc-broker.service
Wants=jellyfishpc-broker.service
ConditionPathExists=$WATCHDOG_DIR/linux_watchdog.py

[Service]
Type=simple
ExecStart=/usr/bin/python3 $WATCHDOG_DIR/linux_watchdog.py
Restart=always
RestartSec=2
User=root
Nice=5
Environment=PYTHONUNBUFFERED=1
Environment="JELLYFISHPC_APP=$INSTALL_DIR/main.py"
Environment="JELLYFISHPC_LAUNCHER=$LAUNCHER"

[Install]
WantedBy=multi-user.target
EOF
    "${SUDO[@]}" install -m 644 "$UNIT_TMP" "/etc/systemd/system/$WATCHDOG_UNIT"
    rm -f "$UNIT_TMP"

    # Systemowy inhibitor idle: działa jako root, więc dziecko NIE może go
    # zatrzymać (poprzedni inhibitor był transient user unitem w jego sesji).
    # Blokuje wygaszanie/automatyczną blokadę ekranu przez cały czas działania.
    INHIBIT_UNIT="jellyfishpc-inhibit.service"
    INHIBIT_TMP="$(mktemp)"
    cat > "$INHIBIT_TMP" <<EOF
[Unit]
Description=JellyfishPC screen idle inhibitor
After=local-fs.target systemd-user-sessions.service

[Service]
Type=simple
ExecStart=/usr/bin/systemd-inhibit --what=idle --mode=block --who=JellyfishPC "--why=Jellyfish Parental Controls blokuje wygaszanie ekranu" /usr/bin/sleep infinity
Restart=always
RestartSec=1
User=root
NoNewPrivileges=yes

[Install]
WantedBy=multi-user.target
EOF
    "${SUDO[@]}" install -m 644 "$INHIBIT_TMP" "/etc/systemd/system/$INHIBIT_UNIT"
    rm -f "$INHIBIT_TMP"

    # User service (restart=always w obrębie sesji). Wpis XDG autostartu
    # woła `jellyfishpc-autostart`, który startuje właśnie ten unit.
    # Bez tego helper zawsze spadał na launcher bez restartu.
    USER_UNIT_DIR="/usr/lib/systemd/user"
    "${SUDO[@]}" install -d -m 755 "$USER_UNIT_DIR"
    USER_UNIT_TMP="$(mktemp)"
    cat > "$USER_UNIT_TMP" <<EOF
[Unit]
Description=Jellyfish Parental Controls (source install)
After=graphical-session.target
PartOf=graphical-session.target
# 0 = bez limitu restartów. Klucz MUSI być w [Unit] - w [Service] systemd
# go ignoruje („Unknown key”), a wtedy Restart=always po kilku awariach
# przestaje podnosić aplikację.
StartLimitIntervalSec=0

[Service]
Type=simple
WorkingDirectory=$INSTALL_DIR
# Przez run_linux.sh, a nie main.py: skrypt wykrywa DISPLAY/XAUTHORITY
# (gniazdo X11, /run/user/<uid>/xauth_*) i czeka, aż XWayland wstanie.
# Bez tego Tk rzucał TclError natychmiast po zalogowaniu i unit wpadał
# w pętlę restartów - wyglądało to dokładnie jak „brak autostartu”.
# JELLYFISHPC_WATCHDOG=0, bo restarty robi systemd (Restart=always).
ExecStart=$INSTALL_DIR/run_linux.sh
Environment=JELLYFISHPC_WATCHDOG=0
Restart=always
# Druga instancja (gdy rootowy watchdog zdążył już wystartować aplikację)
# kończy się kodem 0 - bez tego Restart=always wznawiałby ją co 2 s
# w pętli.
RestartPreventExitStatus=0
RestartSec=2
Environment=PYTHONUNBUFFERED=1
Environment=PYSTRAY_BACKEND=appindicator
PassEnvironment=DISPLAY XAUTHORITY WAYLAND_DISPLAY XDG_SESSION_TYPE XDG_RUNTIME_DIR DBUS_SESSION_BUS_ADDRESS XDG_CURRENT_DESKTOP XDG_SESSION_DESKTOP
TimeoutStopSec=5

[Install]
# default.target, nie graphical-session.target: KDE Plasma nie zawsze
# aktywuje graphical-session.target, więc enable nic by nie dawał.
WantedBy=default.target
EOF
    "${SUDO[@]}" install -m 644 "$USER_UNIT_TMP" "$USER_UNIT_DIR/jellyfishpc.service"
    rm -f "$USER_UNIT_TMP"

    "${SUDO[@]}" systemctl daemon-reload
    "${SUDO[@]}" systemctl enable --now jellyfishpc-broker.service
    "${SUDO[@]}" systemctl try-restart jellyfishpc-broker.service
    # Broker przy starcie przenosi stare config/profile z HOME zaufanego
    # konta do /var/lib/jellyfishpc i usuwa je z HOME. Daj mu chwilę.
    sleep 1
    "${SUDO[@]}" systemctl enable --now "$WATCHDOG_UNIT"
    "${SUDO[@]}" systemctl enable --now "$INHIBIT_UNIT"
    "${SUDO[@]}" systemctl try-restart "$INHIBIT_UNIT"
    echo "    -> jellyfishpc-broker.service (ochrona PIN-u/rol)"
    echo "    -> $WATCHDOG_UNIT (enabled, start przy boocie)"
    echo "    -> $INHIBIT_UNIT (rootowy inhibitor idle - nie do zatrzymania przez dziecko)"

    # Enable user service dla konta, które uruchomiło instalator. Root może
    # to zrobić przez `systemctl --user --machine=user@.host`; jeśli menedżer
    # użytkownika jeszcze nie działa (instalacja bez zalogowanej sesji),
    # pomijamy - unit i tak podniesie rootowy watchdog.
    if command -v systemctl >/dev/null 2>&1 && [ "$INVOKER_UID" -ne 0 ]; then
        if [ -n "$INVOKER_USER" ]; then
            "${SUDO[@]}" systemctl start "user@$INVOKER_UID.service" >/dev/null 2>&1 || true
            # Stary transient inhibitor dziecka (jellyfish-no-idle.service)
            # zastępuje teraz rootowy jellyfishpc-inhibit.service.
            "${SUDO[@]}" systemctl --user "--machine=$INVOKER_USER@.host" \
                stop jellyfish-no-idle.service >/dev/null 2>&1 || true
            "${SUDO[@]}" systemctl --user "--machine=$INVOKER_USER@.host" \
                reset-failed jellyfish-no-idle.service >/dev/null 2>&1 || true
            "${SUDO[@]}" systemctl --user "--machine=$INVOKER_USER@.host" \
                daemon-reload >/dev/null 2>&1 || true
            if "${SUDO[@]}" systemctl --user "--machine=$INVOKER_USER@.host" \
                    enable jellyfishpc.service >/dev/null 2>&1; then
                echo "    -> jellyfishpc.service (user unit, enabled dla $INVOKER_USER)"
            else
                echo "    -> jellyfishpc.service (user unit zapisany; włącz po zalogowaniu:"
                echo "       systemctl --user enable --now jellyfishpc.service)"
            fi
        fi
    fi

    # Diagnostyka: pokaż, czy autostart jest REALNIE zarejestrowany. Wcześniej
    # instalator kończył się komunikatem „gotowe” nawet gdy usługa była
    # wyłączona albo nie wstała - i nikt tego nie zauważał.
    echo "==> Kontrola autostartu"
    if "${SUDO[@]}" systemctl is-enabled --quiet "$WATCHDOG_UNIT"; then
        echo "    [OK] $WATCHDOG_UNIT enabled"
    else
        echo "    [BŁĄD] $WATCHDOG_UNIT nie jest enabled"
    fi
    if "${SUDO[@]}" systemctl is-active --quiet "$WATCHDOG_UNIT"; then
        echo "    [OK] $WATCHDOG_UNIT active"
        echo "    (ostatnie wpisy watchdoga - powinien widzieć Twoją sesję):"
        "${SUDO[@]}" journalctl -u "$WATCHDOG_UNIT" -n 4 --no-pager 2>/dev/null \
            | sed 's/^/      /' || true
    else
        echo "    [BŁĄD] $WATCHDOG_UNIT nie działa - sprawdź:"
        echo "          journalctl -u $WATCHDOG_UNIT -n 50 --no-pager"
    fi
    if "${SUDO[@]}" systemctl is-enabled --quiet "$INHIBIT_UNIT" && \
            "${SUDO[@]}" systemctl is-active --quiet "$INHIBIT_UNIT"; then
        echo "    [OK] $INHIBIT_UNIT enabled i active (rootowy inhibitor idle)"
    else
        echo "    [BŁĄD] $INHIBIT_UNIT nie działa - sprawdź:"
        echo "          journalctl -u $INHIBIT_UNIT -n 50 --no-pager"
    fi
    if ! "${SUDO[@]}" systemctl is-active --quiet jellyfishpc-broker.service; then
        echo "    [BŁĄD] jellyfishpc-broker.service nie działa"
        echo "          journalctl -u jellyfishpc-broker.service -n 50 --no-pager"
    fi
    if [ -f /etc/xdg/autostart/jellyfishpc.desktop ]; then
        echo "    [OK] /etc/xdg/autostart/jellyfishpc.desktop"
    else
        echo "    [BŁĄD] brak wpisu autostartu XDG"
    fi
    # User unit i launcher: najczęstsza przyczyna „wstaje po zalogowaniu
    # tylko czasem” to brak pliku albo brak bitu +x na run_linux.sh.
    if [ -f /usr/lib/systemd/user/jellyfishpc.service ]; then
        echo "    [OK] /usr/lib/systemd/user/jellyfishpc.service"
    else
        echo "    [BŁĄD] brak user unitu - autostart w sesji nie zadziała"
    fi
    if [ -x "$INSTALL_DIR/run_linux.sh" ]; then
        echo "    [OK] $INSTALL_DIR/run_linux.sh wykonywalny"
    else
        echo "    [BŁĄD] $INSTALL_DIR/run_linux.sh nie jest wykonywalny"
    fi
    if [ -x "$AUTOSTART_HELPER" ]; then
        echo "    [OK] $AUTOSTART_HELPER"
    else
        echo "    [BŁĄD] brak $AUTOSTART_HELPER - wpis XDG nie ma czego uruchomić"
    fi
    if command -v systemctl >/dev/null 2>&1 && [ "$INVOKER_UID" -ne 0 ]; then
        STATE="$("${SUDO[@]}" systemctl --user \
            "--machine=${INVOKER_USER:-$INVOKER_UID}@.host" \
            is-enabled jellyfishpc.service 2>/dev/null || true)"
        echo "    [INFO] user unit dla ${INVOKER_USER:-uid $INVOKER_UID}: ${STATE:-nieznany}"
    fi
    echo "    Pełna diagnostyka: jellyfishpc-doctor"
else
    echo "==> Brak systemctl - autostart będzie tylko po zalogowaniu (XDG)."
fi

echo
echo "Gotowe. Uruchom:"
echo "  jellyfishpc"
echo
echo "Kod aplikacji (tylko root): $INSTALL_DIR"
echo "Usunięcie aplikacji wymaga roota (sudo)."
echo "Profil aplikacji: $HOME/.local/share/jellyfishpc"
echo "Wspólny PIN/role: /var/lib/jellyfishpc (usługa jellyfishpc-broker)"
echo "UWAGA: pełna blokada klawisza Super/Alt+Tab wymaga sesji kioskowej"
echo "(sway + XWayland) - szczegóły w README_LINUX.md."
