"""
early_tray.py - NATYCHMIASTOWA ikona w zasobniku systemowym.

Problem, ktory to rozwiazuje: wczesniej ikona pojawiala sie dopiero PO
zaimportowaniu i zainicjowaniu CALEJ aplikacji (config_manager,
timer_engine, overlay, game_detector, appwrite_client, updater, tray_app...).
Uzytkownik przez kilka sekund nie widzial zadnego znaku zycia programu -
z punktu widzenia rodzica "apka sie nie otworzyla".

Ten modul nie importuje NICZEGO z aplikacji poza PIL/pystray, wiec jest
gotowy w kilkadziesiat milisekund. Pokazuje ikone z napisem
"Uruchamianie..." (bez opcji zamykania - dziecko nie moze ubic aplikacji
z zasobnika podczas startu), a startup.py podmienia ja na pelna ikone
(Panel Rodzica / pozostaly czas) gdy tylko reszta bedzie gotowa.
"""

import os
import sys
import threading
import atexit
import tempfile

if sys.platform.startswith("linux"):
    os.environ["PYSTRAY_BACKEND"] = "appindicator"


def _patch_notification_proxy():
    """Nie blokuj startu ikony, gdy org.freedesktop.Notifications jeszcze
    nie istnieje (plasmashell startuje równolegle). Domyślny pystray tworzy
    synchroniczny proxy Gio z auto-startem i czeka do 24 s."""
    if not sys.platform.startswith("linux"):
        return
    try:
        from pystray._util import notify_dbus
        from gi.repository import Gio
    except Exception:
        return
    original = getattr(notify_dbus, "Notifier", None)
    if original is None or getattr(original, "_jellyfish_nonblocking", False):
        return

    class _NonBlockingNotifier(original):
        _jellyfish_nonblocking = True

        def __init__(self):
            self._connection = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            self._notify = Gio.DBusProxy.new_sync(
                self._connection,
                Gio.DBusProxyFlags.DO_NOT_AUTO_START
                | Gio.DBusProxyFlags.DO_NOT_LOAD_PROPERTIES,
                None,
                notify_dbus.DESTINATION,
                notify_dbus.PATH,
                notify_dbus.DESTINATION,
                None,
            )
            self._nid = 0
            self._icon = tempfile.mktemp(".png")

            @atexit.register
            def _cleanup():
                try:
                    os.unlink(self._icon)
                except Exception:
                    pass

    notify_dbus.Notifier = _NonBlockingNotifier


def _app_dir() -> str:
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def _load_image():
    """Ikona BEZ importowania branding.py / icons.py.

    branding.py i icons.py ciagna tkinter i inne moduly aplikacji - a ten
    etap startu ma byc mozliwie najtanszy, wiec szukamy plikow ikony recznie.
    """
    try:
        from PIL import Image
    except Exception:
        return None
    base = _app_dir()
    for rel in (
        os.path.join("assets", "tray_icon.png"),
        os.path.join("assets", "logo.png"),
        os.path.join("assets", "icons", "icon.ico"),
        os.path.join("assets", "icons", "icon.png"),
    ):
        path = os.path.join(base, rel)
        if os.path.isfile(path):
            try:
                return Image.open(path).convert("RGBA").resize((64, 64), Image.LANCZOS)
            except Exception:
                continue
    # Ostatecznosc: rysujemy meduze programowo (ten sam ksztalt co w
    # tray_app._bell_icon), zeby ikona byla ZAWSZE, nawet bez assets/.
    try:
        from PIL import Image, ImageDraw
        img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        color = (35, 197, 94, 255)
        d.ellipse([10, 12, 54, 46], fill=color)
        d.rectangle([10, 29, 54, 44], fill=color)
        d.rectangle([6, 44, 58, 50], fill=color)
        d.rectangle([28, 6, 36, 14], fill=color)
        d.ellipse([27, 48, 37, 58], fill=color)
        return img
    except Exception:
        return None


def _resolve_known_folder(guid: str):
    """Zamienia "{GUID}" na sciezke folderu znanego systemowi (np. Program Files)."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        import uuid
        u = uuid.UUID(guid)

        class _GUID(ctypes.Structure):
            _fields_ = [
                ("Data1", ctypes.c_uint32),
                ("Data2", ctypes.c_uint16),
                ("Data3", ctypes.c_uint16),
                ("Data4", ctypes.c_ubyte * 8),
            ]

        g = _GUID(u.time_low, u.time_mid, u.time_hi_version,
                  (ctypes.c_ubyte * 8)(*u.bytes[8:]))
        ptr = ctypes.c_wchar_p()
        res = ctypes.windll.shell32.SHGetKnownFolderPath(
            ctypes.byref(g), 0, None, ctypes.byref(ptr))
        if res != 0 or not ptr.value:
            return None
        path = ptr.value
        try:
            ctypes.windll.ole32.CoTaskMemFree(ptr)
        except Exception:
            pass
        return path
    except Exception:
        return None


def _normalize_exe_path(path: str) -> str:
    return os.path.normcase(os.path.normpath(os.path.abspath(path)))


def _resolve_registry_exe_path(raw):
    """Sciezka z NotifyIconSettings bywa zapisana jako
    "{GUID_FOLDERU}\\reszta\\sciezki" - rozwijamy prefiks folderu."""
    if not raw:
        return None
    raw = str(raw).strip().strip('"')
    if raw.startswith("{") and "}" in raw:
        end = raw.index("}")
        base = _resolve_known_folder(raw[1:end])
        rest = raw[end + 1:].lstrip("\\/")
        if base:
            return os.path.join(base, rest)
        return None
    return raw


def _tray_entry_matches(raw_path, target_exe: str) -> bool:
    resolved = _resolve_registry_exe_path(raw_path)
    if not resolved:
        return False
    try:
        return _normalize_exe_path(resolved) == _normalize_exe_path(target_exe)
    except Exception:
        return False


def _promote_tray_icon_loop(target_exe: str, max_wait: float = 15.0,
                            interval: float = 0.4):
    """Windows 11 po podmianie exe potrafi utworzyc nowy wpis
    NotifyIconSettings bez wartosci IsPromoted - wtedy Explorer chowa nowa
    ikone do panelu overflow ("strzalka w gore"), wiec z punktu widzenia
    uzytkownika ikona znika z zasobnika. Ustawiamy IsPromoted=1 WYLACZNIE
    wtedy, gdy wpis dla NASZEGO exe istnieje i nie ma jeszcze zadnej decyzji
    (brak wartosci); jawne 0/1 zostawiamy nietkniete."""
    try:
        import time
        import winreg
    except Exception:
        return
    deadline = time.monotonic() + max_wait
    key_path = r"Control Panel\NotifyIconSettings"
    while True:
        try:
            root = winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0,
                                  winreg.KEY_READ)
        except OSError:
            root = None
        if root is not None:
            try:
                index = 0
                while True:
                    try:
                        name = winreg.EnumKey(root, index)
                    except OSError:
                        break
                    index += 1
                    try:
                        sub = winreg.OpenKey(root, name, 0,
                                             winreg.KEY_READ | winreg.KEY_SET_VALUE)
                    except OSError:
                        continue
                    try:
                        try:
                            exe, _ = winreg.QueryValueEx(sub, "ExecutablePath")
                        except OSError:
                            continue
                        if not _tray_entry_matches(exe, target_exe):
                            continue
                        try:
                            winreg.QueryValueEx(sub, "IsPromoted")
                        except FileNotFoundError:
                            try:
                                winreg.SetValueEx(
                                    sub, "IsPromoted", 0, winreg.REG_DWORD, 1)
                            except OSError:
                                pass
                        except OSError:
                            pass
                        return
                    finally:
                        try:
                            winreg.CloseKey(sub)
                        except Exception:
                            pass
            finally:
                try:
                    winreg.CloseKey(root)
                except Exception:
                    pass
        if time.monotonic() >= deadline:
            return
        time.sleep(interval)


_promotion_lock = threading.Lock()
_promotion_started = False


def start_tray_icon_promotion(max_wait: float = 15.0) -> bool:
    """Uruchamia w tle pilnowanie widocznosci ikony w zasobniku (Windows 11).
    Tylko dla spakowanego .exe na Windows - w trybie dev nie ruszamy wpisow
    python.exe, a na Linuksie nie ma czego pilnowac."""
    global _promotion_started
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        return False
    with _promotion_lock:
        if _promotion_started:
            return False
        _promotion_started = True
    try:
        target = os.path.abspath(sys.executable)
        threading.Thread(
            target=_promote_tray_icon_loop, args=(target, max_wait),
            daemon=True, name="tray-promote").start()
    except Exception:
        return False
    return True


class EarlyTray:
    """Minimalna ikona "cos sie dzieje" na czas wczytywania aplikacji."""

    TITLE = "Jellyfish Parental Controls"

    def __init__(self, label: str = "Uruchamianie..."):
        self._label = label
        self._icon = None
        self._thread = None
        self._stopped = False

    def _build_menu(self):
        import pystray
        # Tylko informacja o stanie startu - bez "Zakoncz". Wczesniej ta
        # pozycja robila os._exit(0), wiec dziecko moglo zamknac aplikacje
        # z zasobnika, zanim w ogole wystartowala kontrola rodzicielska.
        return pystray.Menu(
            pystray.MenuItem(lambda item: self._label, None, enabled=False),
        )

    def start(self) -> bool:
        try:
            import pystray
        except Exception:
            return False
        _patch_notification_proxy()
        image = _load_image()
        if image is None:
            return False
        try:
            # Na Linuksie AppIndicator rejestruje nazwę w D-Busie - osobny
            # identyfikator nie koliduje z pełną ikoną. Na Windows zostaje
            # dotychczasowa nazwa, żeby ikona startowa była podmieniana, a
            # nie dodawana jako druga.
            _icon_name = ("JellyfishPC-early" if sys.platform.startswith("linux")
                          else "JellyfishPC")
            self._icon = pystray.Icon(
                _icon_name, image, self.TITLE, menu=self._build_menu())
        except Exception:
            self._icon = None
            return False
        self._thread = threading.Thread(
            target=self._run, daemon=True, name="early-tray")
        self._thread.start()
        # Windows 11: gdy nowy wpis w NotifyIconSettings nie ma jeszcze
        # decyzji o promowaniu, ikona laduje w ukrytym panelu overflow.
        try:
            start_tray_icon_promotion()
        except Exception:
            pass
        return True

    def _run(self):
        try:
            self._icon.run()
        except Exception:
            pass

    def set_label(self, text: str):
        """Zmienia tekst w menu (np. "Wczytywanie...", "Kreator konfiguracji...")."""
        self._label = text
        try:
            self._icon.update_menu()
            self._icon.title = "%s - %s" % (self.TITLE, text)
        except Exception:
            pass

    def stop(self):
        """Zatrzymuje ikone BEZ czekania na watek - nastepna ikona (pelny
        TrayApp) powinna pojawic sie natychmiast, a nie po 2-sekundowym join."""
        if self._icon is None or self._stopped:
            return
        self._stopped = True
        try:
            self._icon.stop()
        except Exception:
            pass

