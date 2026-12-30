"""electron_lock.py - szybki ekran blokady oparty o Electron.

Używany przez TimerEngine/tray_app zamiast lock_overlay.show_lock_overlay,
gdy dostępny jest Electron (electron/runtime/electron.exe). Jeśli Electron
nie jest dostępny - zwraca False i wywołujący użyje ekranu Tkinter.

Protokół z procesem Electron (--lock-host):
  Python -> Electron (stdin):
    {"cmd":"show","payload":{...}}   (manual, facts, napisy)
    {"cmd":"pin_ok"}                 (PIN poprawny - pokaż wybór minut)
    {"cmd":"hide"}
    {"cmd":"error","message":"..."}
  Electron -> Python (stdout):
    {"event":"ready"}
    {"event":"pin","pin":"1234"}                 (etap 1)
    {"event":"unlock","pin":"1234","minutes":30} (etap 2)
"""
import json
import os
import queue
import secrets
import shutil
import socket
import subprocess
import sys
import threading


def _app_root():
    """Folder aplikacji: obok .exe w paczce PyInstaller, obok main.py w dev.

    NIE używamy `__file__` bez sprawdzenia `sys.frozen`: PyInstaller 6 trzyma
    moduły Pythona w `_internal\\`, więc `dirname(__file__)` wskazywałby
    `...\\_internal`, gdzie NIE MA folderu electron\\ (jest obok .exe).
    """
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.abspath(os.path.dirname(__file__))


_PROJECT_ROOT = _app_root()
_ELECTRON_DIR = os.path.join(_PROJECT_ROOT, "electron")
_LOCK_MAIN = os.path.join(_ELECTRON_DIR, "main.js")

_proc = None
_sock = None
_proc_lock = threading.Lock()
_write_lock = threading.Lock()
# Ekran blokady może być pokazany tylko raz naraz - inaczej dwa wątki
# (timer + panel) czytałyby te same zdarzenia z kolejki i gubiły PIN.
_show_lock_guard = threading.Lock()
_events = queue.Queue()
_reader_thread = None


def _electron_exe():
    # W zainstalowanej aplikacji runtime Electrona jest kopiowany do
    # electron/runtime/ (patrz 1_build_exe.bat) - NIE ma tam node_modules
    # ani systemowego Node/Electrona, więc ta ścieżka jest sprawdzana pierwsza.
    for cand in (
        os.path.join(_ELECTRON_DIR, "runtime", "electron.exe"),
        os.path.join(_ELECTRON_DIR, "runtime", "electron"),
        os.path.join(_ELECTRON_DIR, "node_modules", "electron", "dist", "electron.exe"),
        os.path.join(_ELECTRON_DIR, "node_modules", ".bin", "electron.cmd"),
        os.path.join(_ELECTRON_DIR, "node_modules", ".bin", "electron"),
    ):
        if os.path.exists(cand):
            return cand
    return shutil.which("electron") or shutil.which("electron.cmd")


def _start_host():
    global _proc, _sock, _reader_thread
    with _proc_lock:
        if _proc is not None and _proc.poll() is None and _sock is not None:
            return True
        exe = _electron_exe()
        if not exe or not os.path.exists(_LOCK_MAIN):
            return False
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        listener.settimeout(8)
        token = secrets.token_urlsafe(32)
        env = os.environ.copy()
        env.update(JELLYFISH_LOCK_PORT=str(listener.getsockname()[1]), JELLYFISH_LOCK_TOKEN=token)
        try:
            _proc = subprocess.Popen([exe, _LOCK_MAIN, "--lock-host"], cwd=_ELECTRON_DIR,
                                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL, env=env)
            conn, _ = listener.accept()
            conn.settimeout(8)
            reader = conn.makefile("r", encoding="utf-8")
            ready = json.loads(reader.readline())
            if ready.get("event") != "ready" or not secrets.compare_digest(ready.get("token", ""), token):
                raise ValueError("Invalid lock host handshake")
            conn.settimeout(None)
            _sock = conn
        except Exception:
            if _proc is not None and _proc.poll() is None:
                _proc.terminate()
            _proc = None
            return False
        finally:
            listener.close()
        while not _events.empty():
            try:
                _events.get_nowait()
            except queue.Empty:
                break
        def _reader():
            try:
                for line in reader:
                    msg = json.loads(line)
                    if msg.get("event"):
                        _events.put(msg)
            except Exception:
                pass
            finally:
                _events.put({"event": "_closed"})
        _reader_thread = threading.Thread(target=_reader, daemon=True)
        _reader_thread.start()
        return True


def _send(cmd):
    if _proc is None or _proc.poll() is not None or _sock is None:
        if not _start_host():
            return False
    try:
        with _write_lock:
            _sock.sendall((json.dumps(cmd, ensure_ascii=False) + "\n").encode("utf-8"))
        return True
    except OSError:
        return False


def _strings():
    """Napisy ekranu blokady w aktualnym języku (fallback: klucz)."""
    try:
        import lang
        return {
            "title": lang.t("lock_title"),
            "manual_title": lang.t("lock_title"),
            "subtitle": lang.t("lock_subtitle"),
            "manual_subtitle": lang.t("lock_subtitle"),
            "pin_prompt": lang.t("lock_pin_prompt"),
            "confirm_pin": lang.t("lock_confirm_pin"),
            "wrong_pin": lang.t("lock_wrong_pin"),
            "enter_pos": lang.t("lock_enter_pos"),
            "how_many": lang.t("lock_how_many"),
            "unlock": lang.t("lock_unlock"),
            "winl": lang.t("lock_winl"),
            "footer": lang.t("lock_footer"),
            "fact_label": lang.t("fact_label"),
            "fact_hint": lang.t("lock_fact_hint"),
            "power_shutdown": lang.t("lock_power_shutdown"),
            "power_sleep": lang.t("lock_power_sleep"),
            "power_restart": lang.t("lock_power_restart"),
            "power_cancel": lang.t("lock_power_cancel"),
        }
    except Exception:
        return {}


def _facts_for(config):
    try:
        import fun_facts
        child_id = ""
        try:
            import accounts_store
            acc = accounts_store.get_account(getattr(config, "sid", "")) or {}
            child_id = acc.get("device_id", "") or ""
        except Exception:
            child_id = ""
        return list(fun_facts.get_all_active_facts(child_id) or [])[:40]
    except Exception:
        return []


def _wait_event(seconds=0.25):
    try:
        return _events.get(timeout=seconds)
    except queue.Empty:
        return None


def _verify(config, pin):
    try:
        result_fn = getattr(config, "verify_pin_result", None)
        if result_fn is not None:
            ok, locked = result_fn(pin)
            return bool(ok), int(locked or 0)
        return bool(config.verify_pin(pin)), 0
    except Exception:
        return False, 0


def show_lock(config, on_unlock_callback=None, manual=False):
    """Pokazuje ekran blokady w Electron. Zwraca True jeśli obsłużono,
    False jeśli trzeba użyć fallbacku (Tkinter)."""
    if not _start_host():
        return False

    payload = {"manual": bool(manual), "facts": _facts_for(config),
               "strings": _strings()}
    if not _send({"cmd": "show", "payload": payload}):
        return False

    while True:
        if _proc is None or _proc.poll() is not None:
            return False
        ev = _wait_event(0.25)
        if ev is None:
            continue
        kind = ev.get("event")
        if kind == "_closed":
            return False
        if kind == "pin":
            pin = (ev.get("pin") or "").strip()
            ok, locked = _verify(config, pin)
            if not ok:
                try:
                    import lang
                    msg = lang.t("lock_pin_locked", s=locked) if locked else lang.t("lock_wrong_pin")
                except Exception:
                    msg = "Błędny PIN"
                _send({"cmd": "error", "message": msg})
                continue
            if manual:
                # Ręczna blokada (Windows+L): rodzic wraca bez dodawania czasu.
                _send({"cmd": "hide"})
                if on_unlock_callback is not None:
                    try:
                        threading.Thread(target=on_unlock_callback, daemon=True).start()
                    except Exception:
                        pass
                return True
            _send({"cmd": "pin_ok"})
        elif kind == "unlock":
            pin = (ev.get("pin") or "").strip()
            ok, _locked = _verify(config, pin)
            if not ok:
                _send({"cmd": "error", "message": "Błędny PIN"})
                _send({"cmd": "pin_ok"})
                continue
            try:
                minutes = int(ev.get("minutes") or 0)
            except Exception:
                minutes = 0
            if minutes > 0:
                try:
                    config.add_extra_minutes(minutes)
                except Exception:
                    pass
                try:
                    import appwrite_client
                    appwrite_client.push_state_now(config)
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
