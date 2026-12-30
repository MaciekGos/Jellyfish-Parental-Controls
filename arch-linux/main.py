
import ctypes
import os
import sys
import tempfile
import traceback
from datetime import datetime

# pystray na Linuksie wybiera backend przy pierwszym imporcie. Domyślny
# backend GTK tworzy GtkStatusIcon, którego KDE Plasma nie pokazuje w
# zasobniku (ikona jest wtedy niewidoczna, choć proces i menu istnieją).
# AppIndicator/StatusNotifierItem jest natywnie obsługiwany przez KDE.
if sys.platform.startswith("linux"):
    os.environ["PYSTRAY_BACKEND"] = "appindicator"

from single_instance import acquire_instance_mutex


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
# Na Linuksie NIE tworzymy osobnej ikony startowej. KDE/AppIndicator
# rejestruje każdą ikonę jako osobny StatusNotifierItem i po zamknięciu
# ikony startowej w zasobniku zostawała druga, pusta ikona z tooltipem
# "Uruchamianie panelu...". Pełna ikona i tak jest gotowa po zaimportowaniu
# tray_app, więc pokazujemy od razu tylko ją.
if sys.platform.startswith("linux"):
    _EARLY = None
    # Heartbeat dla rootowego watchdoga - od razu po starcie, także przed
    # ciężką inicjalizacją. Bez niego watchdog uznałby świeży proces za
    # zawieszony po okresie łaski.
    try:
        import paths
        import broker_client
        if getattr(paths, "USES_SHARED_CONFIG", False):
            broker_client.start_heartbeat()
    except Exception:
        pass
    # Bezpieczeństwo: poprzednia instancja mogła zostać zabita (kill -9)
    # w trakcie ekranu blokady, gdy globalne skróty KDE/Wayfire były wyłączone.
    # Broker przywróci skróty tylko wtedy, gdy plan jest aktywny i został czas
    # (albo po PIN-ie) - w trakcie blokady zostają zablokowane.
    try:
        import kiosk_block
        kiosk_block.reset()
    except Exception:
        pass
    # Stare skrypty KWin (poprzednie wersje aplikacji) zostają w pamięci
    # kompozytora po aktualizacji - czyścimy je od razu, żeby nie łapały
    # okienek powiadomień (animacja całego pulpitu).
    try:
        import kwin_kiosk
        kwin_kiosk.cleanup_legacy_async()
    except Exception:
        pass
else:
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
