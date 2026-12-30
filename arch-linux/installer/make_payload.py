"""Pakuje dist\\JellyfishPC\\ do payload.zip (wbudowywanego w JellyfishSetup-Windowsx64.exe).
Użycie:  python installer\\make_payload.py dist\\JellyfishPC payload.zip"""
import os
import sys
import zipfile


def main():
    src = sys.argv[1] if len(sys.argv) > 1 else os.path.join("dist", "JellyfishPC")
    out = sys.argv[2] if len(sys.argv) > 2 else "payload.zip"
    if not os.path.isdir(src):
        print(f"[BLAD] Brak folderu {src} - najpierw uruchom 1_build_exe.bat")
        return 1
    n = 0
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for root, _dirs, files in os.walk(src):
            for f in files:
                full = os.path.join(root, f)
                arc = os.path.relpath(full, src).replace("\\", "/")
                z.write(full, arc)
                n += 1
    print(f"Spakowano {n} plikow -> {out} ({os.path.getsize(out) // 1024 // 1024} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
