#!/usr/bin/env bash
# Buduje jednoplikowy instalator Arch Linux: JellyfishSetup-FlowOSx64.pkg
#
# Wynik jest samorozpakowującym się plikiem .pkg: nagłówek instalatora +
# osadzone archiwum tar.gz z aplikacją. Nie trzeba budować na Archu - wystarczy
# bash, tar i sha256sum (np. Git Bash na Windows albo dowolny Linux).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VERSION="$(sed -n 's/^APP_VERSION = "\(.*\)"/\1/p' "$ROOT/version.py" | head -n 1)"
[ -n "$VERSION" ] || { echo "Nie mogę odczytać APP_VERSION z version.py" >&2; exit 1; }

TEMPLATE="$ROOT/arch_installer_template.sh"
[ -f "$TEMPLATE" ] || { echo "Brak $TEMPLATE" >&2; exit 1; }

OUT_DIR="$ROOT/dist-arch"
NAME="JellyfishSetup-FlowOSx64.pkg"
OUT="$OUT_DIR/$NAME"
STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT

PAYLOAD="$STAGE/payload"
mkdir -p "$PAYLOAD"

# Kod aplikacji. Pomijamy backupy, cache i pliki Windows/instalatora.
for file in "$ROOT"/*.py; do
    case "$(basename "$file")" in
        *.bak*|*.pyc|*.pyo) continue ;;
    esac
    cp -a "$file" "$PAYLOAD/"
done

cp -a "$ROOT/assets" "$PAYLOAD/assets"
mkdir -p "$PAYLOAD/electron"
cp -a "$ROOT/electron/main.js" "$ROOT/electron/preload.js" "$ROOT/electron/lock.html" "$PAYLOAD/electron/"
cp -a "$ROOT/electron/renderer" "$ROOT/electron/assets" "$PAYLOAD/electron/"
cp -a "$ROOT/packaging" "$PAYLOAD/packaging"
cp -a "$ROOT/README_LINUX.md" "$PAYLOAD/README_LINUX.md"
cp -a "$ROOT/requirements-linux.txt" "$PAYLOAD/requirements-linux.txt"

find "$PAYLOAD" -type d -name '__pycache__' -prune -exec rm -rf {} + 2>/dev/null || true
find "$PAYLOAD" -type f \( -name '*.pyc' -o -name '*.pyo' -o -name '*.bak*' \) -delete 2>/dev/null || true

PAYLOAD_TGZ="$STAGE/payload.tar.gz"
tar -czf "$PAYLOAD_TGZ" -C "$PAYLOAD" .
PAYLOAD_SHA256="$(sha256sum "$PAYLOAD_TGZ" | awk '{print $1}')"

HEADER="$STAGE/header.sh"
# Normalizuj końce linii - plik .pkg musi mieć nagłówek LF także po budowie
# na Windows, inaczej `awk` nie znajdzie markera payloadu.
tr -d '\r' < "$TEMPLATE" > "$HEADER"
sed -e "s/__JELLYFISHPC_VERSION__/$VERSION/g" \
    -e "s/__JELLYFISHPC_PAYLOAD_SHA256__/$PAYLOAD_SHA256/g" \
    "$HEADER" > "$STAGE/header.final"
mv "$STAGE/header.final" "$HEADER"

mkdir -p "$OUT_DIR"
cat "$HEADER" "$PAYLOAD_TGZ" > "$OUT"
chmod +x "$OUT"

# Kontrola, że nagłówek nie zawiera niepodmienionych placeholderów.
if grep -q '__JELLYFISHPC_VERSION__\|__JELLYFISHPC_PAYLOAD_SHA256__' "$HEADER"; then
    echo "Błąd: niepodmienione placeholdery w nagłówku." >&2
    exit 1
fi

echo "Zbudowano: $OUT"
echo "Wersja:    $VERSION"
echo "Payload:   $PAYLOAD_SHA256"
echo "Rozmiar:   $(wc -c < "$OUT") bajtów"
