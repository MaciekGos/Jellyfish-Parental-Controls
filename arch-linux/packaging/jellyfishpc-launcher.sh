#!/bin/sh
# Systemowy launcher pakietu Arch. Uruchamia aplikację i restartuje ją po
# awarii (prosty watchdog użytkownika). Aby wyłączyć restart:
#   JELLYFISHPC_WATCHDOG=0 jellyfishpc
set -u

APP="/usr/share/jellyfishpc"
PY="/usr/bin/python3"

if [ ! -f "$APP/main.py" ]; then
    echo "Brak $APP/main.py - pakiet jest uszkodzony." >&2
    exit 1
fi

# Tk potrzebuje X11 (na Waylandzie XWayland). Przy autostarcie z sesji
# graficznej zdarza się, że wpis startuje ZANIM istnieje DISPLAY/XAUTHORITY
# albo pulpit ich nie przekazuje. Wcześniej launcher kończył się wtedy
# błędem TclError i migał w pętli restartów - efekt: „autostart nie działa”.
# Gdy brak DISPLAY, szukamy gniazda X11 i pliku Xauthority na dysku.
detect_display() {
    [ -n "${DISPLAY:-}" ] && return 0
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
    if [ -n "${XAUTHORITY:-}" ] && [ -f "$XAUTHORITY" ]; then
        return 0
    fi
    runtime="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
    # KDE trzyma plik jako /run/user/<uid>/xauth_XXXX (nie ~/.Xauthority).
    for candidate in "$runtime"/xauth_* "${HOME:-/nonexistent}/.Xauthority"; do
        [ -f "$candidate" ] || continue
        XAUTHORITY="$candidate"
        export XAUTHORITY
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

if [ "${JELLYFISHPC_WATCHDOG:-1}" = "0" ]; then
    exec "$PY" "$APP/main.py" "$@"
fi

LOG_DIR="${XDG_DATA_HOME:-${HOME:-/tmp}/.local/share}/jellyfishpc/logs"
mkdir -p "$LOG_DIR" 2>/dev/null || true

while :; do
    "$PY" "$APP/main.py" "$@"
    rc=$?
    if [ "$rc" -eq 0 ]; then
        # Kod 0 to m.in. druga instancja - nie restartujemy w pętli.
        exit 0
    fi
    printf '%s watchdog: main.py zakonczyl sie kodem %s, restart za 2 s\n' \
        "$(date '+%Y-%m-%d %H:%M:%S')" "$rc" >> "$LOG_DIR/watchdog.log" 2>/dev/null || true
    sleep 2
done
