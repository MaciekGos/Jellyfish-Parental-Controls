"""kiosk_block.py - blokada powłoki na czas ekranu blokady.

Windows: pełny hook klawiatury + ukrywanie paska zadań (kiosk_block_windows.py).
Linux/Arch: Tk nie potrafi globalnie przechwycić klawisza Super ani skrótów
przekazywanych do menedżera okien. To, co da się zrobić bez roota i bez
dedykowanej sesji, robi sam LockOverlay/PauseOverlay:

- okno na X11 jest `overrideredirect` (poza menedżerem okien - nie da się go
  zminimalizować, zamknąć Alt+F4 ani „przesunąć” animacją KWin),
- `grab_set_global()` przechwytuje klawiaturę X11 (łącznie z Super/Alt+Tab),
- gdy fokus ucieknie (np. przez Alt+Tab), okno jest podnoszone i odzyskuje go,
- na Waylandzie powierzchnia XWayland zajmuje cały ekran (blokuje mysz),
- na KDE Plasma dodatkowo wyłączamy globalne skróty przez D-Bus
  (`org.kde.KGlobalAccel.blockGlobalShortcuts`),
- na Wayfire (FlowOS) wyłączamy skróty przez IPC kompozytora
  (`wayfire/set-config-options`): wszystkie aktywatory klawiaturowe
  (Super, Alt+Tab, Ctrl+Esc, Super+Q itd.) dostają w czasie blokady „none”,
  a po odblokowaniu wracają do zapisanych wartości.
"""

import atexit
import os
import shutil
import subprocess
import sys
import threading


if sys.platform == "win32":
    from kiosk_block_windows import (  # noqa: F401
        enable,
        disable,
        shutdown,
        hide_taskbar,
        show_taskbar,
        lock,
        unlock,
        ensure_hook_thread,
    )
else:
    # Na Linuxie blokujemy globalne skróty pulpitu przez D-Bus (KDE) i
    # brokera (Wayfire). Proces dziecka NIE trzyma migawki skrótów ani nie
    # łączy się bezpośrednio z Wayfire - migawka leży w katalogu roota
    # (/var/lib/jellyfishpc/runtime, 0600), a broker sam rozstrzyga, czy
    # wolno przywrócić skróty (PIN, plan aktywny i pozostały czas > 0).
    _state_lock = threading.Lock()
    _block_count = 0
    _wayfire_locked = False

    def _log(detail, value=None):
        try:
            import debug_log
            if value is None:
                debug_log.log("kiosk_block", detail=detail)
            else:
                debug_log.log("kiosk_block", detail="%s: %r" % (detail, value))
        except Exception:
            pass

    # ------------------------- KDE (KGlobalAccel) -------------------------
    def _block_global_shortcuts(block: bool) -> bool:
        value = "true" if block else "false"
        commands = (
            ["qdbus6", "org.kde.kglobalaccel", "/kglobalaccel",
             "org.kde.KGlobalAccel.blockGlobalShortcuts", value],
            ["qdbus", "org.kde.kglobalaccel", "/kglobalaccel",
             "org.kde.KGlobalAccel.blockGlobalShortcuts", value],
            ["gdbus", "call", "--session", "--dest", "org.kde.kglobalaccel",
             "--object-path", "/kglobalaccel", "--method",
             "org.kde.KGlobalAccel.blockGlobalShortcuts", value],
        )
        for cmd in commands:
            if not shutil.which(cmd[0]):
                continue
            try:
                result = subprocess.run(
                    cmd, timeout=2,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                )
            except Exception:
                continue
            if result.returncode == 0:
                return True
        return False

    # --------------------------- Wayfire (broker) --------------------------
    def _wayfire_disable_shortcuts():
        """Prosi brokera o wyłączenie skrótów Wayfire (migawkę trzyma root)."""
        global _wayfire_locked
        try:
            import broker_client
            res = broker_client.kiosk_lock()
        except Exception as exc:
            _log("broker_kiosk_lock_failed", exc)
            return False
        locked = bool((res or {}).get("locked"))
        if locked:
            _log("wayfire_shortcuts_disabled")
        return locked

    def _wayfire_restore_shortcuts(force=False):
        """Prosi brokera o przywrócenie skrótów. Broker odmówi (forbidden),
        gdy trwa blokada (0 minut) lub jest poza planem, a nie ma świeżej
        zgody po PIN-ie."""
        global _wayfire_locked
        try:
            import broker_client
            res = broker_client.kiosk_restore()
        except Exception as exc:
            _log("broker_kiosk_restore_failed", exc)
            return False
        restored = bool((res or {}).get("restored"))
        if restored:
            _wayfire_locked = False
            _log("wayfire_shortcuts_restored")
        return restored

    def ensure_hook_thread():
        return None

    def enable():
        return None

    def disable():
        return None

    def shutdown():
        reset()

    def hide_taskbar():
        return None

    def show_taskbar():
        return None

    def lock():
        """Zablokuj globalne skróty (wywoływane przez LockOverlay/PauseOverlay)."""
        global _block_count, _wayfire_locked
        with _state_lock:
            _block_count += 1
            if _block_count == 1:
                _block_global_shortcuts(True)
                if _wayfire_disable_shortcuts():
                    _wayfire_locked = True

    def unlock():
        global _block_count, _wayfire_locked
        with _state_lock:
            if _block_count > 0:
                _block_count -= 1
            if _block_count == 0:
                _block_global_shortcuts(False)
                if _wayfire_locked:
                    _wayfire_restore_shortcuts()

    def reset():
        """Zdejmij blokadę (za zgodą brokera).

        Wołane przy starcie aplikacji: jeśli poprzednia instancja została
        zabita w trakcie blokady, broker przywróci skróty tylko wtedy, gdy
        plan jest aktywny i został czas (albo po PIN-ie). W trakcie
        blokady (0 minut) skróty zostają zablokowane - następny ekran
        blokady i tak je ponownie zablokuje.
        """
        global _block_count, _wayfire_locked
        with _state_lock:
            _block_count = 0
            _block_global_shortcuts(False)
            _wayfire_restore_shortcuts(force=True)

    atexit.register(reset)
