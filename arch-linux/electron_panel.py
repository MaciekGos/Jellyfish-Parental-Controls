"""Uruchamianie panelu Electron w systemie Linux."""
import os
import shutil
import subprocess
import sys
import threading

_ROOT = os.path.dirname(os.path.abspath(__file__))
_MAIN = os.path.join(_ROOT, "electron", "main.js")

def _electron():
    custom = os.environ.get("JELLYFISH_ELECTRON")
    if custom and os.path.isfile(custom) and os.access(custom, os.X_OK):
        return custom
    for name in ["electron"] + ["electron%d" % n for n in range(60, 19, -1)]:
        found = shutil.which(name)
        if found:
            return found
    return None

def is_available():
    return bool(_electron() and os.path.isfile(_MAIN))

def _spawn(mode, exe, wait):
    try:
        env = os.environ.copy()
        env["JELLYFISH_PYTHON"] = sys.executable
        proc = subprocess.Popen([exe, _MAIN, mode], cwd=_ROOT, env=env,
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, start_new_session=True)
        if wait:
            return proc.wait() == 0
        return True
    except OSError:
        return False


def _launch(mode, wait=False):
    exe = _electron()
    if not exe or not os.path.isfile(_MAIN):
        return False
    if wait:
        # Kreator startowy musi poczekac na wynik - wolamy synchronicznie.
        return _spawn(mode, exe, wait=True)
    # Panel: nie blokujemy tray-a/Pythona oczekiwaniem na start Electrona.
    threading.Thread(target=_spawn, args=(mode, exe, False), daemon=True,
                     name="electron-launch").start()
    return True

def open_panel():
    return _launch("--panel")

def open_onboarding(wait=False):
    return _launch("--onboarding", wait)
