#!/usr/bin/env bash
# Uruchamia JellyfishPC na Linuxie (Arch). Użyj tego skryptu zamiast main.py,
# żeby zawsze korzystać z zależności z .venv utworzonego przez install_arch.sh.
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PY="$ROOT/.venv/bin/python"

if [ ! -x "$PY" ]; then
    echo "Brak $PY - uruchom najpierw: ./install_arch.sh" >&2
    exit 1
fi
if [ ! -f "$ROOT/main.py" ]; then
    echo "Brak $ROOT/main.py - instalacja jest niekompletna." >&2
    exit 1
fi

# Ścieżkę danych ustala paths.py wg XDG (albo JELLYFISHPC_DATA_ROOT,
# jeśli użytkownik sam go ustawi).

# Na Waylandzie Tk/pystray nie działają - aplikacja potrzebuje X11
# (XWayland). Przy autostarcie z sesji graficznej zdarza się, że wpis
# startuje ZANIM środowisko ma DISPLAY/XAUTHORITY (albo pulpit ich nie
# przekazuje). Wcześniej skrypt kończył się wtedy kodem 1 i menedżer sesji
# nie ponawiał startu - efekt: „autostart nie działa”.
#
# Samo czekanie na zmienną nie pomoże (env procesu się nie zmienia), więc
# gdy DISPLAY brakuje, szukamy gniazda X11 na dysku i pliku Xauthority.
detect_display() {
    if [ -n "${DISPLAY:-}" ]; then
        return 0
    fi
    for sock in /tmp/.X11-unix/X*; do
        [ -S "$sock" ] || continue
        num="${sock##*/X}"
        case "$num" in
            ''|*[!0-9]*) continue ;;
        esac
        DISPLAY=":$num"
        export DISPLAY
        return 0
    done
    return 1
}

detect_xauthority() {
    if [ -n "${XAUTHORITY:-}" ] && [ -f "${XAUTHORITY}" ]; then
        return 0
    fi
    runtime="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
    # KDE trzyma plik jako /run/user/<uid>/xauth_XXXX (nie ~/.Xauthority).
    for candidate in "$runtime"/xauth_* "$HOME/.Xauthority"; do
        [ -f "$candidate" ] || continue
        XAUTHORITY="$candidate"
        export XAUTHORITY
        return 0
    done
    return 0
}

detect_wayland() {
    if [ -n "${WAYLAND_DISPLAY:-}" ]; then
        return 0
    fi
    runtime="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
    for sock in "$runtime"/wayland-*; do
        [ -S "$sock" ] || continue
        case "${sock##*/}" in
            *.lock) continue ;;
        esac
        WAYLAND_DISPLAY="${sock##*/}"
        export WAYLAND_DISPLAY
        return 0
    done
    return 0
}

i=0
while :; do
    if detect_display; then
        break
    fi
    if [ "$i" -ge "${JELLYFISHPC_WAIT_DISPLAY:-40}" ]; then
        echo "Brak DISPLAY (ani gniazda X11) po ${JELLYFISHPC_WAIT_DISPLAY:-40}x0,5 s." >&2
        echo "Uruchom w sesji X11/XWayland." >&2
        exit 1
    fi
    i=$((i + 1))
    sleep 0.5
done
detect_xauthority
detect_wayland

# Prosty watchdog użytkownika: po awarii (kod != 0) uruchamiamy aplikację
# ponownie. To NIE jest odpowiednik Windowsowego Watchdoga SYSTEM - nie
# chroni plików ani nie działa z uprawnieniami roota. Kod 0 oznacza m.in.
# drugą instancję, więc wtedy kończymy, żeby nie wpadać w pętlę.
if [ "${JELLYFISHPC_WATCHDOG:-1}" = "0" ]; then
    exec "$PY" "$ROOT/main.py" "$@"
fi

LOG_DIR="${XDG_DATA_HOME:-${HOME:-/tmp}/.local/share}/jellyfishpc/logs"
mkdir -p "$LOG_DIR" 2>/dev/null || true

while :; do
    "$PY" "$ROOT/main.py" "$@"
    rc=$?
    if [ "$rc" -eq 0 ]; then
        exit 0
    fi
    printf '%s watchdog: main.py zakonczyl sie kodem %s, restart za 2 s\n' \
        "$(date '+%Y-%m-%d %H:%M:%S')" "$rc" >> "$LOG_DIR/watchdog.log" 2>/dev/null || true
    sleep 2
done
