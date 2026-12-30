#!/bin/sh
# jellyfishpc-doctor - diagnostyka autostartu JellyfishPC (Linux/Arch).
#
# Uruchom JAKO UŻYTKOWNIK, na którego koncie ma startować aplikacja:
#     jellyfishpc-doctor
# albo jako root (sprawdzi też usługi systemowe):
#     sudo jellyfishpc-doctor
#
# Każdy wiersz ma postać [OK] / [BŁĄD] / [INFO] - wystarczy wysłać całe
# wyjście, żeby ustalić, który mechanizm autostartu nie działa.
set -u

ok()   { printf '  [OK]   %s\n' "$*"; }
bad()  { printf '  [BŁĄD] %s\n' "$*"; }
info() { printf '  [INFO] %s\n' "$*"; }

CURRENT_UID="$(id -u)"
CURRENT_USER="$(id -un)"

echo "JellyfishPC - diagnostyka autostartu"
echo "użytkownik: $CURRENT_USER (uid $CURRENT_UID)"
echo

echo "1. Sesja graficzna"
info "XDG_SESSION_TYPE=${XDG_SESSION_TYPE:-<brak>}"
info "DISPLAY=${DISPLAY:-<brak>}"
info "WAYLAND_DISPLAY=${WAYLAND_DISPLAY:-<brak>}"
info "XDG_CURRENT_DESKTOP=${XDG_CURRENT_DESKTOP:-<brak>}"
info "XDG_RUNTIME_DIR=${XDG_RUNTIME_DIR:-<brak>}"
if command -v loginctl >/dev/null 2>&1; then
    sess="$(loginctl show-user "$CURRENT_USER" -p Display --value 2>/dev/null || true)"
    info "loginctl Display=${sess:-<brak>}"
    loginctl list-sessions --no-legend 2>/dev/null | sed 's/^/         /' || true
fi
if [ -n "${DISPLAY:-}" ]; then ok "DISPLAY jest ustawiony"; else
    bad "brak DISPLAY - Tk nie wystartuje (na Waylandzie potrzebny XWayland)"
fi
echo

echo "2. Plik autostartu XDG"
for f in /etc/xdg/autostart/jellyfishpc.desktop \
         "$HOME/.config/autostart/jellyfishpc.desktop"; do
    if [ -f "$f" ]; then
        ok "$f"
        if grep -qi '^Hidden=true' "$f" 2>/dev/null; then
            bad "  ...ale ma Hidden=true - pulpit go NIE uruchomi"
        fi
    else
        info "brak $f"
    fi
done
echo

echo "3. Launcher i helper"
for f in /usr/local/bin/jellyfishpc /usr/local/bin/jellyfishpc-autostart \
         /usr/bin/jellyfishpc /usr/bin/jellyfishpc-autostart; do
    if [ -x "$f" ]; then ok "wykonywalny: $f"; fi
done
if [ ! -x /usr/local/bin/jellyfishpc-autostart ] && [ ! -x /usr/bin/jellyfishpc-autostart ]; then
    bad "brak jellyfishpc-autostart - wpis XDG nie ma czego uruchomić"
fi
if [ -x /usr/local/share/jellyfishpc/run_linux.sh ]; then
    if [ -x /usr/local/share/jellyfishpc/.venv/bin/python ]; then
        ok "venv: /usr/local/share/jellyfishpc/.venv/bin/python"
    else
        bad "brak venv - uruchom ponownie install_arch.sh"
    fi
fi
echo

echo "4. Usługa użytkownika (jellyfishpc.service)"
if command -v systemctl >/dev/null 2>&1; then
    if systemctl --user cat jellyfishpc.service >/dev/null 2>&1; then
        ok "unit widoczny dla menedżera użytkownika"
        en="$(systemctl --user is-enabled jellyfishpc.service 2>&1 || true)"
        if [ "$en" = "enabled" ]; then ok "is-enabled: enabled"; else
            info "is-enabled: $en"
            info "napraw (u siebie): systemctl --user enable jellyfishpc.service"
        fi
        ac="$(systemctl --user is-active jellyfishpc.service 2>&1 || true)"
        if [ "$ac" = "active" ]; then ok "is-active: active"; else
            info "is-active: $ac"
            info "ostatnie wpisy unitu:"
            journalctl --user -u jellyfishpc.service -n 8 --no-pager 2>/dev/null \
                | sed 's/^/         /' || true
        fi
        # ExecStart musi wskazywać na istniejący plik - po zmianie pakietu
        # (np. przeniesieniu run_linux.sh) unit potrafi „wisieć” na złej
        # ścieżce i wyglądać jak brak autostartu.
        exec_line="$(systemctl --user cat jellyfishpc.service 2>/dev/null \
            | sed -n 's/^ExecStart=//p' | head -n 1)"
        if [ -n "$exec_line" ]; then
            exec_bin="$(printf '%s' "$exec_line" | awk '{print $1}')"
            if [ -x "$exec_bin" ]; then
                ok "ExecStart wykonywalny: $exec_bin"
            else
                bad "ExecStart nie istnieje lub nie jest wykonywalny: $exec_bin"
                info "napraw: uruchom ponownie ./install_arch.sh"
            fi
        fi
    else
        bad "menedżer użytkownika nie zna jellyfishpc.service"
        info "napraw: uruchom ponownie ./install_arch.sh (instaluje user unit)"
    fi
else
    info "brak systemctl (bez systemd) - autostart tylko przez XDG"
fi
echo

echo "5. Usługi systemowe (root watchdog + broker)"
if [ "$CURRENT_UID" -eq 0 ]; then
    for u in jellyfishpc-source-watchdog.service jellyfishpc-broker.service \
             jellyfishpc-watchdog.service; do
        if systemctl list-unit-files "$u" >/dev/null 2>&1 &&
           systemctl cat "$u" >/dev/null 2>&1; then
            en="$(systemctl is-enabled "$u" 2>&1 || true)"
            ac="$(systemctl is-active "$u" 2>&1 || true)"
            info "$u: enabled=$en active=$ac"
            if [ "$ac" = "active" ]; then ok "$u działa"; else
                bad "$u nie działa - journalctl -u $u -n 50 --no-pager"
            fi
        else
            info "$u: brak unitu"
        fi
    done
else
    info "uruchom jako root, żeby sprawdzić usługi systemowe"
fi
echo

echo "6. Czy aplikacja faktycznie działa"
if command -v pgrep >/dev/null 2>&1; then
    # Odfiltrowane są wpisy samej diagnostyki i powłoki, w której ją
    # uruchomiono - wcześniej skrypt „znajdował” sam siebie.
    hits="$(pgrep -af 'jellyfishpc' 2>/dev/null \
        | grep -v -e 'jellyfishpc_doctor' -e 'jellyfishpc-doctor' \
                  -e 'pgrep' -e 'grep' || true)"
    if [ -n "$hits" ]; then
        printf '%s\n' "$hits" | sed 's/^/         /'
        ok "proces aplikacji znaleziony"
    else
        bad "brak procesu aplikacji"
    fi
fi
echo

echo "7. Ostatnie logi"
LOG_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/jellyfishpc/logs"
if [ -f "$LOG_DIR/app_debug.log" ]; then
    info "app_debug.log (ostatnie 12 linii):"
    tail -n 12 "$LOG_DIR/app_debug.log" | sed 's/^/         /'
    kiosk="$(grep -a 'kiosk.session' -A 1 "$LOG_DIR/app_debug.log" 2>/dev/null | tail -n 2 || true)"
    if [ -n "$kiosk" ]; then
        info "ostatnia sesja wg aplikacji:"
        printf '%s\n' "$kiosk" | sed 's/^/         /'
    fi
else
    info "brak $LOG_DIR/app_debug.log"
fi
if [ -f "$LOG_DIR/watchdog.log" ]; then
    info "watchdog.log (ostatnie 8 linii):"
    tail -n 8 "$LOG_DIR/watchdog.log" | sed 's/^/         /'
fi
if command -v journalctl >/dev/null 2>&1 && [ "$CURRENT_UID" -eq 0 ]; then
    info "journalctl -u jellyfishpc-source-watchdog.service (ostatnie 12):"
    journalctl -u jellyfishpc-source-watchdog.service -n 12 --no-pager 2>/dev/null | sed 's/^/         /' || true
fi
echo
echo "8. Zależności Pythona (venv)"
PYBIN=""
for cand in /usr/local/share/jellyfishpc/.venv/bin/python \
            /usr/share/jellyfishpc/.venv/bin/python \
            "$(command -v python3 2>/dev/null || true)"; do
    if [ -n "$cand" ] && [ -x "$cand" ]; then PYBIN="$cand"; break; fi
done
if [ -z "$PYBIN" ]; then
    bad "nie znaleziono interpretera Pythona"
else
    info "interpreter: $PYBIN"
    for mod in PIL pystray mss pygame psutil keyring Xlib; do
        if "$PYBIN" -c "import $mod" >/dev/null 2>&1; then
            ok "import $mod"
        else
            bad "brak modułu $mod (brak tła blokady, ikony w zasobniku lub dźwięków)"
        fi
    done
fi
echo

echo "9. Narzędzia do zrzutu ekranu (tło blokady/pauzy)"
found_shot=0
for tool in spectacle kgrim grim gnome-screenshot scrot import; do
    if command -v "$tool" >/dev/null 2>&1; then
        info "jest: $tool"
        found_shot=1
    fi
done
if [ "$found_shot" -eq 0 ]; then
    bad "brak żadnego narzędzia - tło blokady będzie gradientem"
fi
desk="$(printf '%s' "${XDG_CURRENT_DESKTOP:-}" | tr '[:lower:]' '[:upper:]')"
case "$desk" in
  *KDE*|*PLASMA*)
    if command -v spectacle >/dev/null 2>&1; then
        ok "KDE: Spectacle dostępny (to on robi zrzut pulpitu)"
    else
        bad "KDE bez Spectacle - doinstaluj: sudo pacman -S spectacle"
    fi ;;
  *)
    if [ -n "${KDE_FULL_SESSION:-}" ] && command -v spectacle >/dev/null 2>&1; then
        ok "KDE: Spectacle dostępny (to on robi zrzut pulpitu)"
    fi ;;
esac
echo
echo "Gotowe. Wyślij całe powyższe wyjście, jeśli autostart nadal nie działa."
