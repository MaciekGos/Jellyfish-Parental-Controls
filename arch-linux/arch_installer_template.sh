#!/usr/bin/env bash
# JellyfishPC - jednoplikowy instalator dla Arch Linux.
#
# Ten plik jest generowany przez build_arch_installer.sh. Na końcu pliku
# znajduje się archiwum tar.gz z aplikacją; instalator rozpakowuje je do
# katalogu tymczasowego, a następnie instaluje systemowo (jak pakiet Arch).
#
# Użycie:
#   chmod +x JellyfishSetup-FlowOSx64.pkg
#   ./JellyfishSetup-FlowOSx64.pkg
#   ./JellyfishSetup-FlowOSx64.pkg --yes
#
# Instalator wymaga Arch Linux (pacman) i uprawnień root. Jeśli nie jest
# uruchomiony jako root, sam podniesie uprawnienia przez sudo/doas/run0/pkexec.
set -Eeuo pipefail

APP_NAME="JellyfishPC"
VERSION="__JELLYFISHPC_VERSION__"
PAYLOAD_SHA256="__JELLYFISHPC_PAYLOAD_SHA256__"
PAYLOAD_MARKER="__JELLYFISHPC_PAYLOAD_BELOW__"

APP_DIR="/usr/share/jellyfishpc"
TRUSTED_UID=""
for _candidate in "${SUDO_USER:-}" "${PKEXEC_UID:-}"; do
    if [ -n "$_candidate" ] && id -u "$_candidate" >/dev/null 2>&1; then
        TRUSTED_UID="$(id -u "$_candidate")"
        break
    fi
done
WATCHDOG_USER_SERVICE="jellyfishpc-watchdog.service"
SOURCE_WATCHDOG_SERVICE="jellyfishpc-source-watchdog.service"

ASSUME_YES=0
SELF_UPDATE=0
ORIGINAL_ARGS=("$@")
TMP_DIR=""
STAGE_APP=""
OLD_APP=""
INSTALL_OK=0

SELF="$(readlink -f -- "$0" 2>/dev/null || printf '%s' "$0")"

info() {
    printf '==> %s\n' "$*"
}

warn() {
    printf 'UWAGA: %s\n' "$*" >&2
}

die() {
    printf 'BŁĄD: %s\n' "$*" >&2
    exit 1
}

usage() {
    cat <<EOF
$APP_NAME $VERSION - jednoplikowy instalator dla Arch Linux

Użycie:
  $0 [--yes] [--self-update]

Opcje:
  -y, --yes   nie pytaj o potwierdzenie (przydatne w skryptach)
      --self-update  aktualizacja w tle; zachowaj dotychczasowe konto zaufane
  -h, --help  pokaż tę pomoc
      --version  pokaż wersję instalatora

Instalator:
  * doinstalowuje zależności Pythona przez pacman,
  * instaluje aplikację w $APP_DIR,
  * tworzy polecenie /usr/bin/jellyfishpc i wpis w menu,
  * instaluje autostart XDG oraz usługi systemd (broker i watchdog roota),
  * nie usuwa danych użytkownika z ~/.local/share/jellyfishpc.

Wymagania: Arch Linux (pacman), systemd, połączenie z repozytoriami Arch
albo wcześniej zainstalowane zależności.
EOF
}

cleanup() {
    local rc=$?
    if [ -n "${TMP_DIR:-}" ]; then
        rm -rf -- "$TMP_DIR" 2>/dev/null || true
    fi
    if [ -n "${STAGE_APP:-}" ]; then
        rm -rf -- "$STAGE_APP" 2>/dev/null || true
    fi
    if [ -n "${OLD_APP:-}" ] && [ -d "$OLD_APP" ]; then
        if [ "${INSTALL_OK:-0}" -eq 1 ]; then
            rm -rf -- "$OLD_APP" 2>/dev/null || true
        else
            # Instalacja nie doszła do końca - przywróć poprzednią wersję.
            rm -rf -- "$APP_DIR" 2>/dev/null || true
            mv -- "$OLD_APP" "$APP_DIR" 2>/dev/null || true
        fi
    fi
    return "$rc"
}
trap cleanup EXIT

while [ "$#" -gt 0 ]; do
    case "$1" in
        -y|--yes)
            ASSUME_YES=1
            ;;
        --self-update)
            ASSUME_YES=1
            SELF_UPDATE=1
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        --version)
            printf '%s %s\n' "$APP_NAME" "$VERSION"
            exit 0
            ;;
        --)
            shift
            break
            ;;
        *)
            die "nieznana opcja: $1 (użyj --help)"
            ;;
    esac
    shift
done

[ -f "$SELF" ] || die "nie mogę znaleźć własnego pliku instalatora."

# ---------------------------------------------------------------------------
# Uprawnienia roota
# ---------------------------------------------------------------------------
if [ "$(id -u)" -ne 0 ]; then
    printf '%s\n' "Instalator wymaga uprawnień root. Podnoszę uprawnienia..." >&2
    if command -v sudo >/dev/null 2>&1; then
        exec sudo "$SELF" "${ORIGINAL_ARGS[@]}"
    elif command -v doas >/dev/null 2>&1; then
        exec doas "$SELF" "${ORIGINAL_ARGS[@]}"
    elif command -v run0 >/dev/null 2>&1; then
        exec run0 "$SELF" "${ORIGINAL_ARGS[@]}"
    elif command -v pkexec >/dev/null 2>&1; then
        exec pkexec "$SELF" "${ORIGINAL_ARGS[@]}"
    else
        die "brak sudo/doas/run0/pkexec. Uruchom instalator jako root."
    fi
fi

command -v pacman >/dev/null 2>&1 || \
    die "to nie jest Arch Linux (brak pacman). Instalator jest przeznaczony dla Archa i pochodnych."

for tool in tar sha256sum awk tail mktemp install; do
    command -v "$tool" >/dev/null 2>&1 || die "brak wymaganego narzędzia: $tool"
done

# ---------------------------------------------------------------------------
# Odczyt i weryfikacja osadzonego payloadu
# ---------------------------------------------------------------------------
PAYLOAD_LINE="$(awk -v marker="$PAYLOAD_MARKER" '
    $0 == marker { print NR + 1; exit }
' "$SELF" 2>/dev/null || true)"

case "$PAYLOAD_LINE" in
    ''|*[!0-9]*)
        die "uszkodzony instalator: nie znaleziono osadzonego archiwum."
        ;;
esac

ACTUAL_SHA256="$(tail -n +"$PAYLOAD_LINE" "$SELF" | sha256sum | awk '{print $1}')"
if [ "$ACTUAL_SHA256" != "$PAYLOAD_SHA256" ]; then
    die "uszkodzony instalator: suma SHA-256 payloadu nie zgadza się."
fi

TMP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/jellyfishpc-installer.XXXXXX")"
info "Rozpakowywanie aplikacji"
tail -n +"$PAYLOAD_LINE" "$SELF" | tar --warning=no-timestamp -xzf - -C "$TMP_DIR" || \
    die "nie udało się rozpakować archiwum instalatora."

for required in \
    main.py \
    paths.py \
    linux_watchdog.py \
    assets/logo.png \
    packaging/jellyfishpc-launcher.sh \
    packaging/jellyfishpc-watchdog.service \
    packaging/jellyfishpc-broker.service
do
    [ -e "$TMP_DIR/$required" ] || \
        die "archiwum instalatora jest niekompletne (brak $required)."
done

printf '\n%s %s - instalator Arch Linux\n' "$APP_NAME" "$VERSION"
printf 'Aplikacja zostanie zainstalowana w: %s\n' "$APP_DIR"
printf 'Dane użytkowników pozostaną w: ~/.local/share/jellyfishpc\n\n'

if [ "$ASSUME_YES" -ne 1 ]; then
    if [ ! -t 0 ]; then
        die "brak terminala do potwierdzenia. Użyj --yes."
    fi
    printf 'Kontynuować? [T/n] '
    read -r answer || die "nie udało się odczytać odpowiedzi."
    case "${answer:-t}" in
        t|T|tak|TAK|y|Y|yes|YES) ;;
        *) printf 'Anulowano.\n'; exit 0 ;;
    esac
fi

# ---------------------------------------------------------------------------
# Zależności systemowe
# ---------------------------------------------------------------------------
CORE_DEPS=(
    python
    python-pillow
    python-psutil
    electron
    python-pystray
    python-pygame
    python-xlib
    python-keyring
    python-mss
    tk
    xdg-utils
)

info "Instalacja zależności systemowych przez pacman"
if ! pacman -S --needed --noconfirm "${CORE_DEPS[@]}"; then
    die "nie udało się doinstalować zależności. Sprawdź połączenie i wpisy w /etc/pacman.conf."
fi

command -v python3 >/dev/null 2>&1 || \
    die "brak /usr/bin/python3 po instalacji pakietu python."

# ---------------------------------------------------------------------------
# Zatrzymanie poprzedniej instalacji
# ---------------------------------------------------------------------------
info "Zatrzymywanie poprzedniej wersji (jeśli działa)"

if command -v systemctl >/dev/null 2>&1; then
    if systemctl cat "$WATCHDOG_USER_SERVICE" >/dev/null 2>&1; then
        systemctl stop "$WATCHDOG_USER_SERVICE" >/dev/null 2>&1 || true
    fi
    if systemctl cat "$SOURCE_WATCHDOG_SERVICE" >/dev/null 2>&1; then
        systemctl disable --now "$SOURCE_WATCHDOG_SERVICE" >/dev/null 2>&1 || true
        info "Wyłączono stary watchdog instalacji źródłowej."
    fi
fi

# Zatrzymaj usługi użytkowników, żeby nie odtworzyły procesu w trakcie podmiany.
if command -v loginctl >/dev/null 2>&1 && command -v runuser >/dev/null 2>&1; then
    while read -r uid user _rest; do
        [ -n "${uid:-}" ] || continue
        case "$uid" in ''|*[!0-9]*) continue ;; esac
        [ -d "/run/user/$uid" ] || continue
        runuser -u "$user" -- env XDG_RUNTIME_DIR="/run/user/$uid" \
            systemctl --user stop jellyfishpc.service \
            >/dev/null 2>&1 || true
    done < <(loginctl list-users --no-legend 2>/dev/null || true)
fi

# Stary autostart źródłowy (install_arch.sh) może uruchamiać kod z katalogu
# użytkownika zamiast nowej instalacji systemowej. Zachowujemy kopię.
cleanup_old_source_autostart() {
    local user="${SUDO_USER:-}" home file backup src_dir
    if [ -z "$user" ] && [ -n "${PKEXEC_UID:-}" ] && command -v getent >/dev/null 2>&1; then
        user="$(getent passwd "$PKEXEC_UID" 2>/dev/null | cut -d: -f1 || true)"
    fi
    [ -n "$user" ] || return 0
    [ "$user" != "root" ] || return 0
    command -v getent >/dev/null 2>&1 || return 0
    home="$(getent passwd "$user" 2>/dev/null | cut -d: -f6 || true)"
    [ -n "$home" ] && [ -d "$home" ] || return 0
    file="$home/.config/autostart/jellyfishpc.desktop"
    [ -f "$file" ] || return 0
    grep -q 'run_linux.sh' "$file" 2>/dev/null || return 0

    backup="${file}.bak.$(date +%Y%m%d%H%M%S)"
    mv -- "$file" "$backup" || return 0
    info "Wyłączono stary autostart źródłowy (kopia: $backup)."

    src_dir="$(sed -n 's/^Exec=//p' "$backup" 2>/dev/null | head -n 1 | sed 's|/run_linux.sh$||')"
    if [ -n "$src_dir" ]; then
        pkill -TERM -f "$src_dir/main.py" >/dev/null 2>&1 || true
    fi
}
cleanup_old_source_autostart

pkill -TERM -f '/usr/share/jellyfishpc/main.py' >/dev/null 2>&1 || true
sleep 1

# ---------------------------------------------------------------------------
# Instalacja plików
# ---------------------------------------------------------------------------
info "Instalowanie plików aplikacji"
STAGE_APP="/usr/share/.jellyfishpc-new.$$"
rm -rf -- "$STAGE_APP"
install -d -m 755 "$STAGE_APP"
cp -a "$TMP_DIR"/. "$STAGE_APP"/

find "$STAGE_APP" -type d -name '__pycache__' -prune -exec rm -rf {} + 2>/dev/null || true
find "$STAGE_APP" -type f \( -name '*.pyc' -o -name '*.pyo' \) -delete 2>/dev/null || true
chown -R root:root "$STAGE_APP"
# a+rX dodaje tylko odczyt/wejście; NIE usuwa zapisu dla group/other.
# Gdy źródła miały tryb 664/777, dziecko mogło podmienić kod aplikacji.
chmod -R u+rwX,go+rX,go-w "$STAGE_APP"

if [ -e "$APP_DIR" ]; then
    OLD_APP="${APP_DIR}.old.$$"
    rm -rf -- "$OLD_APP"
    mv -- "$APP_DIR" "$OLD_APP"
fi
mv -- "$STAGE_APP" "$APP_DIR"
STAGE_APP=""

install -Dm755 "$APP_DIR/packaging/jellyfishpc-launcher.sh" /usr/bin/jellyfishpc
install -Dm755 "$APP_DIR/packaging/jellyfishpc-autostart.sh" /usr/bin/jellyfishpc-autostart
install -Dm755 "$APP_DIR/packaging/jellyfishpc-kiosk.sh" /usr/bin/jellyfishpc-kiosk

install -Dm644 "$APP_DIR/packaging/jellyfishpc.desktop" \
    /usr/share/applications/jellyfishpc.desktop
install -Dm644 "$APP_DIR/packaging/jellyfishpc-autostart.desktop" \
    /etc/xdg/autostart/jellyfishpc.desktop
install -Dm644 "$APP_DIR/packaging/jellyfishpc-kiosk.desktop" \
    /usr/share/wayland-sessions/jellyfishpc-kiosk.desktop
install -Dm644 "$APP_DIR/packaging/jellyfishpc.service" \
    /usr/lib/systemd/user/jellyfishpc.service
install -Dm644 "$APP_DIR/packaging/jellyfishpc-watchdog.service" \
    /usr/lib/systemd/system/jellyfishpc-watchdog.service
install -Dm644 "$APP_DIR/packaging/jellyfishpc-broker.service" \
    /usr/lib/systemd/system/jellyfishpc-broker.service
install -Dm644 "$APP_DIR/packaging/watchdog.conf.example" \
    /etc/jellyfishpc/watchdog.conf.example
install -Dm644 "$APP_DIR/assets/logo.png" /usr/share/pixmaps/jellyfishpc.png

INSTALL_OK=1

# ---------------------------------------------------------------------------
# Usługi i autostart
# ---------------------------------------------------------------------------
if command -v systemctl >/dev/null 2>&1; then
    # Wspólne dane brokera. Tylko konto, które uruchomiło instalator, jest
    # zaufane przy pierwszej konfiguracji - dziecko nie może podstawić PIN-u.
    # Tworzymy je TYLKO gdy broker naprawdę może wystartować (systemd);
    # inaczej aplikacja widziałaby "chroniony" katalog bez działającego
    # brokera i nie mogłaby zapisać nawet własnego PIN-u.
    install -d -m 700 /var/lib/jellyfishpc
    if [ "$SELF_UPDATE" -eq 1 ]; then
        info "Aktualizacja zachowuje dotychczasowe konto zaufane."
    elif [ -n "$TRUSTED_UID" ]; then
        printf '%s\n' "$TRUSTED_UID" > /var/lib/jellyfishpc/trusted_uid
        chmod 600 /var/lib/jellyfishpc/trusted_uid
        chown root:root /var/lib/jellyfishpc/trusted_uid
    fi
    systemctl daemon-reload >/dev/null 2>&1 || true
    if systemctl enable --now jellyfishpc-broker.service >/dev/null 2>&1; then
        # Nadinstalowanie zostawia działający stary proces - przeładuj kod.
        systemctl try-restart jellyfishpc-broker.service >/dev/null 2>&1 || true
        info "Włączono broker wspólnych ustawień (ochrona PIN-u i ról)."
    else
        warn "nie udało się uruchomić jellyfishpc-broker.service."
    fi
    if systemctl enable "$WATCHDOG_USER_SERVICE" >/dev/null 2>&1; then
        info "Włączono watchdog systemowy (start przy boocie)."
    else
        warn "nie udało się włączyć $WATCHDOG_USER_SERVICE."
    fi
    if systemctl restart "$WATCHDOG_USER_SERVICE" >/dev/null 2>&1; then
        info "Uruchomiono watchdog; aplikacja startuje w aktywnej sesji graficznej."
    else
        warn "nie udało się uruchomić $WATCHDOG_USER_SERVICE. Sprawdź: systemctl status $WATCHDOG_USER_SERVICE"
    fi
else
    warn "brak systemctl - zainstalowano wpis autostart XDG, ale bez rootowego watchdoga."
fi

printf '\nGotowe. %s %s został zainstalowany.\n\n' "$APP_NAME" "$VERSION"
printf 'Uruchomienie:        jellyfishpc\n'
printf 'Konfiguracja:        /etc/jellyfishpc/watchdog.conf.example\n'
printf 'Dokumentacja:        %s/README_LINUX.md\n' "$APP_DIR"
printf 'Profil użytkownika: ~/.local/share/jellyfishpc\n'
printf 'Wspólny PIN/role:    /var/lib/jellyfishpc (broker roota)\n\n'
printf 'Pełna blokada Super/Alt+Tab wymaga sesji kioskowej (sway + XWayland).\n'
printf 'Szczegóły i ograniczenia Linuksa są w README_LINUX.md.\n'

exit 0
__JELLYFISHPC_PAYLOAD_BELOW__
