#!/usr/bin/env bash
# Buduje Flatpaka JellyfishPC i (domyślnie) instaluje go w profilu użytkownika.
#
# Wymaga: flatpak, flatpak-builder oraz runtime/SDK org.freedesktop 26.08:
#   sudo flatpak install flathub org.freedesktop.Platform//26.08 org.freedesktop.Sdk//26.08
#
# Użycie:
#   ./build-flatpak.sh            # zbuduj i zainstaluj (--user) do testów
#   ./build-flatpak.sh --bundle   # zbuduj i zapisz dist-arch/io.github.MaciekGos.JellyfishPC.flatpak
#
# Uwaga: flatpak-builder nie radzi sobie ze spacjami/znakami spoza ASCII
# w ścieżce manifestu ("Invalid refspec"), dlatego drzewo źródłowe jest
# kopiowane do katalogu roboczego w /tmp/opencode bez spacji.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ARCH_DIR="$(cd "$HERE/.." && pwd)"
APP_ID="io.github.MaciekGos.JellyfishPC"
MANIFEST_NAME="$APP_ID.yml"
DIST_DIR="$ARCH_DIR/dist-arch"

WORK_DIR="${FLATPAK_WORK_DIR:-/tmp/opencode/fpwork/arch-linux}"
STATE_DIR="${FLATPAK_STATE_DIR:-/tmp/opencode/flatpak-state}"
REPO_DIR="${FLATPAK_REPO_DIR:-/tmp/opencode/flatpak-repo}"
BUILD_DIR="${FLATPAK_BUILD_DIR:-/tmp/opencode/flatpak-build}"

mkdir -p "$(dirname "$WORK_DIR")" "$STATE_DIR" "$REPO_DIR"
rm -rf "$WORK_DIR"
cp -a "$ARCH_DIR" "$WORK_DIR"
rm -rf "$WORK_DIR/flatpak/.flatpak-builder" "$WORK_DIR/flatpak/build-dir"

cd "$WORK_DIR/flatpak"
if [ "${1:-}" = "--bundle" ]; then
    rm -rf "$BUILD_DIR"
    mkdir -p "$BUILD_DIR"
    flatpak-builder --state-dir="$STATE_DIR" --force-clean --repo="$REPO_DIR" \
        "$BUILD_DIR" "$MANIFEST_NAME"
    mkdir -p "$DIST_DIR"
    flatpak build-bundle "$REPO_DIR" "$DIST_DIR/$APP_ID.flatpak" "$APP_ID"
    echo "Zapisano: $DIST_DIR/$APP_ID.flatpak"
else
    rm -rf "$BUILD_DIR"
    mkdir -p "$BUILD_DIR"
    flatpak-builder --state-dir="$STATE_DIR" --force-clean --user --install \
        --install-deps-from=flathub --repo="$REPO_DIR" "$BUILD_DIR" "$MANIFEST_NAME"
    echo "Zainstalowano. Uruchom: flatpak run $APP_ID"
fi
