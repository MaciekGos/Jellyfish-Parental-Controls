"""Pakuje dist\\JellyfishPC\\ do payload.zip (wbudowywanego w JellyfishSetup-Windowsx64.exe).

Dodatkowo zapisuje payload.sha256 (skrot SHA-256 zipa), ktory jest
wbudowany w JellyfishSetup-Windowsx64.exe i sluzy do weryfikacji, ze
rozpakowywany payload.zip jest kompletny i niezmieniony.

Użycie:  python installer\\make_payload.py dist\\JellyfishPC payload.zip"""
import hashlib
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
    digest = hashlib.sha256()
    with open(out, "rb") as payload_file:
        for chunk in iter(lambda: payload_file.read(1024 * 1024), b""):
            digest.update(chunk)
    digest_path = os.path.splitext(out)[0] + ".sha256"
    with open(digest_path, "w", encoding="utf-8", newline="\n") as digest_file:
        digest_file.write(digest.hexdigest() + "\n")
    print(f"Spakowano {n} plikow -> {out} ({os.path.getsize(out) // 1024 // 1024} MB)")
    print(f"SHA-256: {digest.hexdigest()} -> {digest_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
