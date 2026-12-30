#!/bin/sh
# XDG autostart helper. Najpierw próbuje user service (Restart=always),
# a gdy systemd nie jest dostępny - uruchamia zwykły launcher z pętlą.
set -u

if command -v systemctl >/dev/null 2>&1 &&
   systemctl --user cat jellyfishpc.service >/dev/null 2>&1; then
    systemctl --user start --no-block jellyfishpc.service >/dev/null 2>&1 || true
    i=0
    while [ "$i" -lt 10 ]; do
        sleep 0.5
        if systemctl --user is-active --quiet jellyfishpc.service; then
            exit 0
        fi
        i=$((i + 1))
    done
fi

exec /usr/bin/jellyfishpc
