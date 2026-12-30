#!/bin/sh
# Sesja kioskowa: sway z XWaylandem uruchamia JellyfishPC jako jedyną
# aplikację. Tk nie ma backendu Wayland, więc potrzebny jest XWayland
# (sway włącza go przez „xwayland enable”). Wcześniejsza wersja używała
# cage, który nie uruchamia XWaylanda - aplikacja Tk nie miała wtedy
# żadnego DISPLAY i sesja kończyła się błędem.
#
# Wymaga: sudo pacman -S sway xorg-xwayland
# Nie jest włączana automatycznie; wybierz sesję „JellyfishPC Kiosk”
# w menedżerze logowania albo skonfiguruj autologin na konto dziecka.
set -u

if ! command -v sway >/dev/null 2>&1; then
    echo "Brak sway. Zainstaluj: sudo pacman -S sway xorg-xwayland" >&2
    exit 1
fi

RUNTIME="${XDG_RUNTIME_DIR:-/tmp}"
CONFIG="$(mktemp "$RUNTIME/jellyfishpc-sway.XXXXXX")" || exit 1
trap 'rm -f "$CONFIG"' EXIT INT TERM

cat > "$CONFIG" <<'EOF'
# Minimalna konfiguracja kioskowa: brak paska, brak terminala, brak
# domyślnych skrótów sway. Klawisze trafiają do JellyfishPC/Tk.
xwayland enable
default_border none
default_floating_border none
hide_edge_borders both
focus_follows_mouse no

exec /bin/sh -c 'while :; do /usr/bin/jellyfishpc; sleep 2; done'
EOF

# dbus-run-session daje aplikacji sesyjną magistralę D-Bus (tray/AppIndicator)
# mimo że sway nie uruchamia pełnego pulpitu.
if command -v dbus-run-session >/dev/null 2>&1; then
    exec dbus-run-session -- sway --config "$CONFIG"
fi
exec sway --config "$CONFIG"
