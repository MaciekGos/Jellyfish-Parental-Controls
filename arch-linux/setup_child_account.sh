#!/usr/bin/env bash
# Opcjonalna pomoc: utwórz zwykłe konto dziecka bez wheel/sudo.
# Uruchamiaj jako root: sudo ./setup_child_account.sh
set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
    echo "Uruchom jako root: sudo ./setup_child_account.sh" >&2
    exit 1
fi

read -r -p "Nazwa konta dziecka: " CHILD
if [ -z "${CHILD:-}" ]; then
    echo "Pusta nazwa." >&2
    exit 1
fi
if ! [[ "$CHILD" =~ ^[a-z_][a-z0-9_-]{0,31}$ ]]; then
    echo "Nieprawidłowa nazwa (małe litery, cyfry, _ -)." >&2
    exit 1
fi
if id "$CHILD" >/dev/null 2>&1; then
    echo "Konto $CHILD już istnieje." >&2
    exit 1
fi

useradd -m -s /bin/bash "$CHILD"
passwd "$CHILD"

# Na wszelki wypadek usuń z grup administracyjnych (świeże konto ich nie ma).
for group in wheel sudo; do
    if getent group "$group" >/dev/null 2>&1; then
        gpasswd -d "$CHILD" "$group" >/dev/null 2>&1 || true
    fi
done

echo
echo "Utworzono konto: $CHILD (bez wheel/sudo)."
echo "Zaloguj się na nie i skonfiguruj profil dziecka."
echo "Autostart i rootowy watchdog uruchomią aplikację po zalogowaniu."
