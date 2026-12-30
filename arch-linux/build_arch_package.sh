#!/usr/bin/env bash
# Buduje i instaluje prawdziwy pakiet Arch (.pkg.tar.zst) przez makepkg.
# Wymaga base-devel i uruchomienia jako zwykły użytkownik (makepkg nie
# działa jako root); pacman poprosi o hasło przy instalacji.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

if [ "$(id -u)" -eq 0 ]; then
    echo "Nie uruchamiaj makepkg jako root. Uruchom jako zwykły użytkownik." >&2
    exit 1
fi
if ! command -v makepkg >/dev/null 2>&1; then
    echo "Brak makepkg. Doinstaluj base-devel: sudo pacman -S --needed base-devel" >&2
    exit 1
fi

VERSION="$(python -c 'import version; print(version.APP_VERSION)')"
if [ "$VERSION" != "$(sed -n 's/^pkgver=//p' PKGBUILD)" ]; then
    echo "UWAGA: pkgver w PKGBUILD różni się od version.py ($VERSION)." >&2
    echo "Popraw pkgver w PKGBUILD przed budową." >&2
    exit 1
fi

TARBALL="jellyfishpc-$VERSION.tar.gz"
STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT

mkdir -p "$STAGE/jellyfishpc-$VERSION"
# Kopia źródeł bez środowiska, buildów, testów i artefaktów Windows.
tar -cf - \
    --exclude='./.venv' \
    --exclude='./.freebuff' \
    --exclude='./.pytest_cache' \
    --exclude='./__pycache__' \
    --exclude='*/__pycache__' \
    --exclude='./build-linux' \
    --exclude='./dist-linux' \
    --exclude='./tests' \
    --exclude='./local_test' \
    --exclude='./guide-assets' \
    --exclude='./installer' \
    --exclude='./legacy' \
    --exclude='./*.tar.gz' \
    --exclude='./app_debug.log' \
    --exclude='./build_log.txt' \
    --exclude='./build_arch_package.sh' \
    . | tar -xf - -C "$STAGE/jellyfishpc-$VERSION"

tar -czf "$ROOT/$TARBALL" -C "$STAGE" "jellyfishpc-$VERSION"

echo "==> makepkg -si (pakiet + instalacja)"
makepkg -si

echo
echo "Gotowe. Uruchom: jellyfishpc"
echo "Autostart systemowy: /etc/xdg/autostart/jellyfishpc.desktop"
echo "Dane użytkownika:    ~/.local/share/jellyfishpc"
