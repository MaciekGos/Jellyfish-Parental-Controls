
import ctypes
import os
import sys
import tempfile
import traceback
from datetime import datetime

from single_instance import acquire_instance_mutex


# Tryb mostka IPC dla Electron: uruchamiany przez electron/main.js jako
# `JellyfishPC.exe --ipc-backend`. MUSI być obsłużony PRZED mutexem
# pojedynczej instancji i przed startem tray-a - inaczej drugi proces
# natychmiast by się zamknął albo pokazał drugą ikonę w zasobniku.
if "--ipc-backend" in sys.argv:
    _here = os.path.dirname(os.path.abspath(
        sys.executable if getattr(sys, "frozen", False) else __file__))
    os.chdir(_here)
    import ipc_backend
    ipc_backend.main()
    sys.exit(0)


def _startup_dir() -> str:
    """Ten sam wybor co paths._app_dir(), ale zduplikowany tu celowo: ten
    fragment MUSI zadzialac zanim jakikolwiek inny modul (w tym paths.py)
    zdazy sie zaimportowac, wiec nie moze od niczego zalezec."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


_APP_DIR = _startup_dir()
os.chdir(_APP_DIR)


def _emergency_log(context: str, exc: BaseException) -> None:
    """Logowanie uzywane WYLACZNIE zanim jestesmy pewni, ze reszta modulow
    aplikacji (debug_log.py, paths.py) w ogole dala sie zaimportowac."""
    _ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    text = f"\n--- [{_ts}] [{context}] ---\n" + "".join(
        traceback.format_exception(type(exc), exc, exc.__traceback__)
    )
    for path in (
        os.path.join(_APP_DIR, "app_debug.log"),
        os.path.join(tempfile.gettempdir(), "JellyfishPC_app_debug.log"),
    ):
        try:
            with open(path, "a", encoding="utf-8") as f:
                f.write(text)
        except Exception:
            pass
    try:
        print(text)
    except Exception:
        pass
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(
            0,
            "Jellyfish Parental Controls nie moglo sie uruchomic.\n\n"
            f"Blad: {exc}\n\n"
            "Szczegoly zapisano w pliku app_debug.log obok programu "
            "oraz w folderze Temp.",
            "Jellyfish Parental Controls - blad startu",
            0x10,  # MB_ICONERROR
        )
    except Exception:
        pass


try:
    _INSTANCE_MUTEX = acquire_instance_mutex()
except Exception as _mutex_exc:
    _emergency_log("single_instance_mutex_failed", _mutex_exc)
    _INSTANCE_MUTEX = True
if _INSTANCE_MUTEX is None:
    sys.exit(0)


# faulthandler z zapisem zrzutu WSZYSTKICH watkow do app_debug.log - lapie
# natywne zgony procesu (SDL2/pygame/tk/DLL), ktorych try/except nie widzi.
try:
    import faulthandler
    try:
        _fh_file = open(os.path.join(_APP_DIR, "app_debug.log"), "a", encoding="utf-8")
        faulthandler.enable(_fh_file)
    except Exception:
        faulthandler.enable()
except Exception:
    pass

try:
    import ctypes
    ctypes.windll.kernel32.FreeConsole()
except Exception:
    pass

try:
    # KRYTYCZNE dla poprawnego dzialania na wielu monitorach o roznym
    # skalowaniu - musi sie wykonac zanim powstanie JAKIEKOLWIEK okno Tk.
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # PER_MONITOR_DPI_AWARE
    except Exception:
        ctypes.windll.user32.SetProcessDPIAware()
    if hasattr(sys, "setswitchinterval"):
        sys.setswitchinterval(0.002)
except Exception:
    pass


# NATYCHMIASTOWA ikona w zasobniku - ZANIM zaczniemy wczytywac cokolwiek
# z aplikacji. Uzytkownik widzi "program juz dziala" w ulamku sekundy
# zamiast czekac na pelny start; startup.run() podmieni ja na pelna ikone.
try:
    import early_tray
    _EARLY = early_tray.EarlyTray()
    if not _EARLY.start():
        _EARLY = None
except Exception:
    _EARLY = None


# Etapowy start: najpierw to, co MUSI byc gotowe od razu (konfiguracja,
# timer, nakladki, ikona), a synchronizacja z baza i sprawdzanie
# aktualizacji startuja juz w tle, po pokazaniu ikony - patrz startup.py.
if __name__ == "__main__":
    try:
        import startup
        startup.run(early=_EARLY, emergency_log=_emergency_log)
    except SystemExit:
        raise
    except Exception as e:
        traceback.print_exc()
        try:
            import debug_log
            debug_log.log("main_crash", e)
        except Exception:
            _emergency_log("main_crash_debuglog_failed", e)
            try:
                import ctypes
                ctypes.windll.user32.MessageBoxW(
                    0,
                    "Jellyfish Parental Controls napotkalo blad i musialo sie "
                    f"zamknac.\n\nBlad: {e}\n\n"
                    "Szczegoly zapisano w logach aplikacji (app_debug.log).",
                    "Jellyfish Parental Controls - blad",
                    0x10,
                )
            except Exception:
                pass
