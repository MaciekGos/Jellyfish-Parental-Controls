"""electron_panel.py - uruchamia Panel Rodzica w Electron.

Panel jest osobnym oknem/procesem (main.js w trybie --panel) i rozmawia
z Pythonem przez `JellyfishPC.exe --ipc-backend`. Dzięki temu zamknięcie
panelu nie ubija tray-a, a jego otwarcie jest natychmiastowe.

Gdy Electron nie jest dostępny (np. stara instalacja bez electron/runtime),
zwraca False i tray_app buduje dotychczasowy panel w Tkinterze.
"""
import os
import subprocess
import tempfile
import threading

import electron_lock


def _log(msg: str) -> None:
    try:
        path = os.path.join(tempfile.gettempdir(), "JellyfishPC_electron.log")
        with open(path, "a", encoding="utf-8") as f:
            f.write(msg + "\n")
    except Exception:
        pass


def is_available() -> bool:
    return electron_lock.is_available()


def _spawn(mode: str, exe: str, main_js: str, wait: bool) -> bool:
    try:
        proc = subprocess.Popen(
            [exe, main_js, mode],
            cwd=electron_lock._ELECTRON_DIR,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
        )
        _log(f"start {mode}: {exe} {main_js}")
        if wait:
            proc.wait()
            _log(f"koniec {mode}, kod={proc.returncode}")
        return True
    except Exception as exc:
        _log(f"start {mode} nieudany: {exc!r}")
        return False


def _launch(mode: str, wait: bool = False) -> bool:
    exe = electron_lock._electron_exe()
    main_js = electron_lock._LOCK_MAIN
    if not exe or not os.path.exists(main_js):
        _log(f"brak electrona: exe={exe!r} main={main_js!r}")
        return False
    if wait:
        # Kreator startowy musi poczekac na wynik - wolamy synchronicznie.
        return _spawn(mode, exe, main_js, wait=True)
    # Panel: NIE blokujemy watku tray-a/Pythona (Popen na Windows potrafi
    # dlugo czekac, gdy antywirus skanuje ~190 MB electron.exe). Startujemy
    # w tle i od razu wracamy True.
    threading.Thread(
        target=_spawn, args=(mode, exe, main_js, False),
        daemon=True, name=f"electron-{mode.lstrip('-') or 'launch'}",
    ).start()
    return True


def open_panel() -> bool:
    return _launch("--panel")


def open_onboarding(wait: bool = False) -> bool:
    """Uruchamia kreator konfiguracji w Electron.

    `wait=True` blokuje, dopóki użytkownik nie zamknie okna (albo nie
    ukończy kreatora) - potrzebne przy starcie aplikacji, gdzie Python
    musi poczekać na wynik, zamiast odpalać równolegle kreator Tkintera.
    """
    return _launch("--onboarding", wait=wait)
