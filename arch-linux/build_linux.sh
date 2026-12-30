#!/usr/bin/env bash
# Opcjonalnie: zbuduj samodzielny folder dist-linux/JellyfishPC na Arch.
# Wymaga wcześniejszego ./install_arch.sh (venv z zależnościami).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PY="$ROOT/.venv/bin/python"

if [ ! -x "$PY" ]; then
    echo "Brak .venv - uruchom ./install_arch.sh" >&2
    exit 1
fi

"$PY" -m pip install --upgrade pyinstaller

cd "$ROOT"
"$PY" -m PyInstaller --noconfirm --clean --windowed --onedir \
    --name JellyfishPC \
    --distpath "$ROOT/dist-linux" \
    --workpath "$ROOT/build-linux" \
    --specpath "$ROOT/build-linux" \
    --add-data "$ROOT/assets:assets" \
    --hidden-import pystray._xorg \
    --hidden-import PIL._tkinter_finder \
    --hidden-import PIL.ImageTk \
    --collect-all pygame \
    "$ROOT/main.py"

echo "Gotowe: $ROOT/dist-linux/JellyfishPC/JellyfishPC"
