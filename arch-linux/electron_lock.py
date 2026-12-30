"""electron_lock.py - szybki ekran blokady oparty o Electron.

Używany przez TimerEngine/tray_app zamiast lock_overlay.show_lock_overlay,
gdy dostępny jest Electron (node_modules/.bin/electron). Jeśli Electron nie
jest dostępny (np. zainstalowana apka bez node_modules) - zwraca False i
wywołujący powinien użyć dotychczasowego ekranu Tkinter.

Protokół z procesem Electron (--lock-host):
  Python -> Electron (stdin):  {"cmd":"show","payload":{...}}
                              {"cmd":"hide"}
                              {"cmd":"error","message":"..."}
  Electron -> Python (stdout): {"event":"ready"}
                              {"event":"unlock","pin":"...","minutes":N}
"""
import json
import os
import shutil
import subprocess
import threading
import time

_PROJECT_ROOT = os.path.abspath(os.path.dirname(__file__))
_ELECTRON_DIR = os.path.join(_PROJECT_ROOT, "electron")
_LOCK_MAIN = os.path.join(_ELECTRON_DIR, "main.js")

_proc = None
_proc_lock = threading.Lock()
_ready = threading.Event()
_unlock = threading.Event()
_unlock_data = None
_reader_thread = None


def _electron_exe():
    cand = os.path.join(_ELECTRON_DIR, "node_modules", ".bin", "electron.cmd")
    if os.path.exists(cand):
        return cand
    # Linux/mac: bin bez .cmd
    cand2 = os.path.join(_ELECTRON_DIR, "node_modules", ".bin", "electron")
    if os.path.exists(cand2):
        return cand2
    return shutil.which("electron") or shutil.which("electron.cmd")


def _start_host():
    global _proc, _reader_thread
    with _proc_lock:
        if _proc is not None and _proc.poll() is None:
            return True
        exe = _electron_exe()
        if not exe or not os.path.exists(_LOCK_MAIN):
            return False
        try:
            _proc = subprocess.Popen(
                [exe, _LOCK_MAIN, "--lock-host"],
                cwd=_ELECTRON_DIR,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
            )
        except Exception:
            _proc = None
            return False
        _ready.clear()
        _unlock.clear()

        def _reader():
            global _unlock_data
            try:
                for line in _proc.stdout:
                    line = (line or "").strip()
                    if not line:
                        continue
                    try:
                        msg = json.loads(line)
                    except Exception:
                        continue
                    if msg.get("event") == "ready":
                        _ready.set()
                    elif msg.get("event") == "unlock":
                        _unlock_data = msg
                        _unlock.set()
            except Exception:
                pass
            _ready.set()

        _reader_thread = threading.Thread(target=_reader, daemon=True)
        _reader_thread.start()
        # czekaj na gotowość (max 8s)
        _ready.wait(8.0)
        return True


def _send(cmd):
    global _proc
    if _proc is None or _proc.poll() is not None:
        if not _start_host():
            return False
    try:
        _proc.stdin.write(json.dumps(cmd, ensure_ascii=False) + "\n")
        _proc.stdin.flush()
        return True
    except Exception:
        return False


def show_lock(config, on_unlock_callback=None, manual=False):
    """Pokazuje ekran blokady w Electron. Zwraca True jeśli obsłużono,
    False jeśli trzeba użyć fallbacku (Tkinter)."""
    if not _start_host():
        return False
    _unlock.clear()
    global _unlock_data
    _unlock_data = None
    if not _send({"cmd": "show", "payload": {"manual": bool(manual)}}):
        return False

    # Czekaj na odblokowanie (PIN weryfikowany tu, w Pythonie).
    while True:
        if _proc is None or _proc.poll() is not None:
            return False
        if _unlock.wait(0.2):
            break

    data = _unlock_data or {}
    pin = (data.get("pin") or "").strip()
    try:
        minutes = int(data.get("minutes") or 0)
    except Exception:
        minutes = 0
    if minutes < 0:
        minutes = 0

    ok = False
    try:
        ok = bool(config.verify_pin(pin))
    except Exception:
        ok = False

    if not ok:
        _send({"cmd": "error", "message": "Błędny PIN"})
        # wróć do czekania
        return show_lock(config, on_unlock_callback=on_unlock_callback, manual=manual)

    # PIN poprawny - dodaj minuty i ukryj.
    try:
        if minutes > 0:
            config.add_extra_minutes(minutes)
    except Exception:
        pass
    _send({"cmd": "hide"})
    if on_unlock_callback is not None:
        try:
            threading.Thread(target=on_unlock_callback, daemon=True).start()
        except Exception:
            try:
                on_unlock_callback()
            except Exception:
                pass
    return True


def hide_lock():
    _send({"cmd": "hide"})


def is_available():
    return _electron_exe() is not None and os.path.exists(_LOCK_MAIN)
