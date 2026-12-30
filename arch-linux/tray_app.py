import os
import sys

if sys.platform.startswith("linux"):
    os.environ["PYSTRAY_BACKEND"] = "appindicator"

import pystray
from PIL import Image, ImageDraw, ImageTk
import atexit
import tempfile
import tkinter as tk
from tkinter import ttk
from tkinter import font as tkfont
import window_dialog as messagebox
import threading
import time
import os
import sys
import json
import subprocess
import webbrowser
import tk_manager
import lang
import branding
import icons
import paths


class _LazyModule:
    """Modul ladowany dopiero przy pierwszym uzyciu atrybutu.

    appwrite_client pociaga caly stos Appwrite (HTTP, Realtime, schemat),
    a tray potrzebuje go dopiero przy akcjach panelu lub synchronizacji w tle.
    Dzieki temu start ikony nie czeka na te importy.
    """
    def __init__(self, name):
        object.__setattr__(self, "_name", name)
        object.__setattr__(self, "_module", None)

    def _load(self):
        mod = object.__getattribute__(self, "_module")
        if mod is None:
            import importlib
            mod = importlib.import_module(object.__getattribute__(self, "_name"))
            object.__setattr__(self, "_module", mod)
        return mod

    def __getattr__(self, name):
        return getattr(self._load(), name)

    def __setattr__(self, name, value):
        setattr(self._load(), name, value)


appwrite_client = _LazyModule("appwrite_client")
import accounts_store
import windows_accounts
import broker_client
import config_manager
import shared_settings
from licenses_data import LICENSE_DEPENDENCIES, MIXKIT_SOUND
from theme import Theme
import scroll_utils
from version import APP_VERSION


def _patch_notification_bootstrap():
    """Na Linuksie pystray przy starcie tworzy synchroniczny proxy do
    org.freedesktop.Notifications. Jeśli plasmashell jeszcze nie wystawił tej
    usługi, Gio czeka domyślnie 24 s i ikona wisi na "Uruchamianie panelu".
    Tworzymy proxy bez auto-startu i bez ładowania właściwości, więc start
    trayu nie czeka na usługę; powiadomienia działają, gdy jest dostępna."""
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


_patch_notification_bootstrap()


def restart_app():
    """Restartuje CAŁĄ aplikację (nowy proces zamiast bieżącego) - używane
    po dodaniu/zmianie adresu bazy Appwrite w Panelu Rodzica, żeby ustawienia
    Appwrite i synchronizacja lokalnych dzieci zostały zastosowane od zera,
    czysto, bez pozostałości starego stanu w pamięci procesu."""
    try:
        python = sys.executable
        os.execv(python, [python] + sys.argv[1:])
    except Exception as e:
        print(f"[TrayApp] Nie udało się zrestartować aplikacji automatycznie: {e}")

def _fmt_hm(total_minutes) -> str:
    total_minutes = max(0, int(round(total_minutes)))
    h = total_minutes // 60
    m = total_minutes % 60
    if h and m:
        return f"{h}h {m:02d}m"
    if h:
        return f"{h}h"
    return f"{m}m"

def _fmt_hhmm(total_minutes) -> str:
    total_minutes = max(0, int(round(total_minutes)))
    h = total_minutes // 60
    m = total_minutes % 60
    return f"{h:02d}:{m:02d}"


def _rounded_rect_points(x1, y1, x2, y2, r):
    """Punkty zaokrąglonego prostokąta dla create_polygon(smooth=True)."""
    r = max(0, min(r, (x2 - x1) / 2, (y2 - y1) / 2))
    return [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
            x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
            x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]


def _rounded_corners(frame, radius=14, bg=None):
    """Wizualnie zaokrągla rogi zwykłego tk.Frame.

    Tkinter nie ma natywnego promienia ramek, więc w każdym rogu kładziemy
    mały Canvas, który zamalowuje fragment tła rodzica i rysuje wycinek
    koła w kolorze karty. Środek i krawędzie karty zostają nietknięte, więc
    układ (pack/grid) nie zmienia się ani o piksel. Canvasy są podnoszone
    nad treść, żeby nie schowały się pod pierwszym dodanym widgetem.
    """
    try:
        fill = frame.cget("bg")
    except Exception:
        return
    if bg is None:
        try:
            bg = frame.master.cget("bg")
        except Exception:
            bg = fill
    try:
        has_border = int(frame.cget("highlightthickness") or 0) > 0
    except Exception:
        has_border = False
    border = str(frame.cget("highlightbackground")) if has_border else ""
    if has_border:
        # Square highlight border zostawiłby kwadratowe rogi pod łukami -
        # zdejmujemy go i rysujemy cienkie linie krawędzi pod zaokrągleniem.
        try:
            frame.configure(highlightthickness=0)
        except Exception:
            pass

    # place() w ramce z padx/pady startuje DOPIERO za paddingiem, więc
    # rogi trzeba cofnąć ujemnym offsetem do rzeczywistych krawędzi karty.
    try:
        pad_x = int(float(str(frame.cget("padx"))))
    except Exception:
        pad_x = 0
    try:
        pad_y = int(float(str(frame.cget("pady"))))
    except Exception:
        pad_y = 0

    r = max(2, int(radius))
    corners = []
    edges = []

    if has_border:
        for _name in ("top", "bottom", "left", "right"):
            edge = tk.Frame(frame, bg=border, bd=0, highlightthickness=0)
            edge.place(x=-pad_x, y=-pad_y, width=1, height=1)
            edges.append(edge)

    scale = 4
    big = 2 * r * scale
    def _tk_to_rgba(color):
        try:
            rr, gg, bb = frame.winfo_rgb(color)
            return (rr // 256, gg // 256, bb // 256, 255)
        except Exception:
            s = str(color).lstrip("#")
            if len(s) == 3:
                s = "".join(c * 2 for c in s)
            if len(s) == 6:
                try:
                    return (int(s[0:2], 16), int(s[2:4], 16),
                            int(s[4:6], 16), 255)
                except Exception:
                    pass
            return (0, 0, 0, 255)
    fill_rgba = _tk_to_rgba(fill)
    bg_rgba = _tk_to_rgba(bg)
    border_rgba = _tk_to_rgba(border) if has_border else None
    base_img = Image.new("RGBA", (big, big), bg_rgba)
    d = ImageDraw.Draw(base_img)
    d.ellipse([0, 0, big - 1, big - 1], fill=fill_rgba)
    if has_border and border_rgba is not None:
        d.ellipse([0, 0, big - 1, big - 1], outline=border_rgba,
                  width=scale)
    half = r * scale
    quadrant_boxes = (
        (0, 0, half, half),
        (half, 0, big, half),
        (0, half, half, big),
        (half, half, big, big),
    )
    for idx, anchor in enumerate(("nw", "ne", "sw", "se")):
        qimg = base_img.crop(quadrant_boxes[idx])
        small = qimg.resize((r, r), Image.LANCZOS)
        photo = ImageTk.PhotoImage(small)
        cv = tk.Canvas(frame, width=r, height=r, bg=bg,
                       highlightthickness=0, bd=0)
        cv.create_image(0, 0, image=photo, anchor="nw")
        cv._corner_photo = photo
        if anchor == "nw":
            cv.place(x=-pad_x, y=-pad_y, anchor="nw")
        elif anchor == "ne":
            cv.place(relx=1.0, x=pad_x, y=-pad_y, anchor="ne")
        elif anchor == "sw":
            cv.place(x=-pad_x, rely=1.0, y=pad_y, anchor="sw")
        else:
            cv.place(relx=1.0, rely=1.0, x=pad_x, y=pad_y, anchor="se")
        corners.append(cv)

    def _layout(event=None):
        try:
            w = frame.winfo_width()
            h = frame.winfo_height()
        except Exception:
            return
        if edges:
            top, bottom, left, right = edges
            top.place_configure(x=-pad_x, y=-pad_y, width=w, height=1)
            bottom.place_configure(x=-pad_x, y=h - pad_y - 1, width=w, height=1)
            left.place_configure(x=-pad_x, y=-pad_y, width=1, height=h)
            right.place_configure(x=w - pad_x - 1, y=-pad_y, width=1, height=h)
            for edge in edges:
                try:
                    edge.lift()
                except Exception:
                    pass
        for cv in corners:
            try:
                cv.lift()
            except Exception:
                pass

    frame.bind("<Configure>", _layout, add="+")
    frame.bind("<Map>", _layout, add="+")
    try:
        frame.after_idle(_layout)
        frame.after(80, _layout)
    except Exception:
        pass
    return corners


def _shade(hex_color: str, factor: float) -> str:
    h = hex_color.lstrip("#")
    try:
        r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    except Exception:
        return hex_color
    return "#%02x%02x%02x" % (
        max(0, min(255, int(r * factor))),
        max(0, min(255, int(g * factor))),
        max(0, min(255, int(b * factor))),
    )


class RoundedButton(tk.Canvas):
    """Przycisk z zaokrąglonymi rogami dla Panelu Rodzica.

    Tk nie ma promienia w tk.Button, więc rysujemy tło na Canvasie, a tekst
    (i opcjonalną ikonę) trzymamy w etykiecie wyśrodkowanej na wierzchu.
    Obsługuje kolory, wariant outline, ikony Phosphor i stan wyłączony.
    """

    def __init__(self, parent, text, command, color, parent_bg, card_bg,
                 disabled_bg, muted, border, enabled=True, outline=False,
                 icon_key=None, pady=6, font=("Segoe UI", 10, "bold"),
                 radius=12):
        self._text = text
        self._command = command
        self._color = color
        self._parent_bg = parent_bg
        self._card_bg = card_bg
        self._disabled_bg = disabled_bg
        self._muted = muted
        self._border = border
        self._enabled = bool(enabled)
        self._outline = bool(outline)
        self._icon_key = icon_key
        self._radius = radius
        self._hover = False

        f = tkfont.Font(font=font)
        height = max(30, f.metrics("linespace") + pady * 2 + 8)
        width = f.measure(text) + 44 + (24 if icon_key else 0)

        super().__init__(parent, bg=parent_bg, height=height, width=width,
                         highlightthickness=0, bd=0, takefocus=0,
                         cursor=("hand2" if enabled else "arrow"))

        self._label = tk.Label(
            self, text=text, bg=color, fg="#ffffff", font=font, bd=0,
            padx=(8 if icon_key else 0), pady=0,
            compound=("left" if icon_key else "none"))
        self._win = self.create_window(0, 0, window=self._label,
                                       anchor="center")

        for w in (self, self._label):
            w.bind("<Button-1>", self._on_click)
            w.bind("<Enter>", self._on_enter)
            w.bind("<Leave>", self._on_leave)
        self.bind("<Configure>", lambda _e: self._apply())
        self.after_idle(self._apply)

    def _colors(self):
        if not self._enabled:
            fill = self._disabled_bg
            fg = self._muted
            border = self._border if self._outline else fill
        elif self._outline:
            fill = self._card_bg
            fg = self._color
            border = self._color
        else:
            fill = self._color
            fg = "#ffffff"
            border = fill
        if self._hover and self._enabled and not self._outline:
            fill = _shade(fill, 0.9)
            border = fill
        return fill, fg, border

    def _apply(self):
        fill, fg, border = self._colors()
        try:
            self._label.configure(bg=fill, fg=fg)
            if self._icon_key:
                photo = branding.get_icon_photo(self._icon_key, 16, fg, "bold")
                if photo is not None:
                    self._label.configure(image=photo)
                    self._label.image = photo
        except Exception:
            pass

        try:
            w = max(2, self.winfo_width())
            h = max(2, self.winfo_height())
        except Exception:
            return
        self.delete("btnshape")
        self.create_polygon(
            _rounded_rect_points(1, 1, w - 1, h - 1, self._radius),
            smooth=True, fill=fill, outline=border, width=1,
            tags="btnshape")
        self.tag_lower("btnshape")
        try:
            self.coords(self._win, w / 2, h / 2)
        except Exception:
            pass

    def _on_click(self, event=None):
        if self._enabled and self._command:
            self._command()

    def _on_enter(self, event=None):
        if self._enabled:
            self._hover = True
            self._apply()

    def _on_leave(self, event=None):
        if self._hover:
            self._hover = False
            self._apply()

    def set_enabled(self, enabled):
        self._enabled = bool(enabled)
        try:
            self.configure(cursor=("hand2" if enabled else "arrow"))
        except Exception:
            pass
        self._apply()


class _SkeletonBar(tk.Canvas):
    """Zaokrąglony, pojedynczy „pasek” szkieletu ładowania (skeleton)."""

    def __init__(self, parent, bg, color, height=12, radius=6, width=140):
        super().__init__(parent, bg=bg, height=height, width=width,
                         highlightthickness=0, bd=0)
        self._color = color
        self._radius = radius
        self._shape = None
        self.bind("<Configure>", lambda _event: self._redraw())
        try:
            self.after_idle(self._redraw)
        except Exception:
            pass

    def _redraw(self):
        try:
            w = max(2, self.winfo_width())
            h = max(2, self.winfo_height())
            self.delete("all")
            self._shape = self.create_polygon(
                _rounded_rect_points(1, 1, w - 1, h - 1, self._radius),
                smooth=True, fill=self._color, outline="")
        except Exception:
            pass

    def set_color(self, color):
        self._color = color
        try:
            if self._shape is not None:
                self.itemconfig(self._shape, fill=color)
        except Exception:
            pass

class TrayApp:
    def __init__(self, config, timer, overlay, setup_incomplete=False):
        self.config  = config
        self.timer   = timer
        self.overlay = overlay
        self.setup_incomplete = setup_incomplete
        self._icon   = None

    def _load_icon(self, pct=1.0) -> Image.Image:
        custom = self._custom_tray_icon()
        if custom is not None:
            return custom
        return self._bell_icon(pct)

    _TRAY_ICON_NAME = "jellyfishpc"

    def _tray_icon_theme(self):
        """Zapisuje ikonę w formacie motywu ikon (hicolor/NxN/apps) i zwraca
        katalog motywu. Panel paska (FlowOS/AppIndicator) czyta ikonę z
        motywu wskazanego przez IconThemePath - nie potrafi wczytać
        tymczasowej ścieżki pliku, którą pystray podaje w IconName, więc bez
        tego ikona jest niewidoczna. Obwódka jest już w pliku ikony - tu jej
        nie dorysowujemy, tylko skalujemy oryginał."""
        if getattr(self, "_tray_theme_base", None):
            return self._tray_theme_base
        try:
            img = self._custom_tray_icon()
            if img is None:
                return None
            base = os.path.join(os.path.expanduser("~"), ".local", "share",
                                "jellyfishpc", "tray-icons")
            for size in (16, 22, 24, 32, 48, 64, 128, 256):
                d = os.path.join(base, "hicolor", f"{size}x{size}", "apps")
                os.makedirs(d, exist_ok=True)
                img.resize((size, size), Image.LANCZOS).save(
                    os.path.join(d, self._TRAY_ICON_NAME + ".png"), "PNG")
            self._tray_theme_base = base
            return base
        except Exception:
            return None

    def _reapply_indicator_icon(self):
        """Ponownie ustawia nazwę ikony z motywu (zwraca False dla GLib)."""
        try:
            ind = getattr(self._icon, "_appindicator", None)
            base = getattr(self, "_tray_theme_base", None)
            if ind is None or not base:
                return False
            ind.set_icon_theme_path(base)
            ind.set_icon(self._TRAY_ICON_NAME)
        except Exception:
            pass
        return False

    def _apply_appindicator_icon(self):
        """Wskazuje panelowi ikonę z motywu zamiast pliku tymczasowego.
        Wywoływane po zmianie ikony, bo pystray nadpisuje nazwę plikiem
        tymczasowym. Gdy ikona się nie zmienia, nie wołamy tego w pętli -
        ponowne ustawianie nazwy co sekundę powodowało miganie w panelu."""
        try:
            ind = getattr(self._icon, "_appindicator", None)
            if ind is None:
                return
            base = self._tray_icon_theme()
            if not base:
                return
            ind.set_icon_theme_path(base)
            ind.set_icon(self._TRAY_ICON_NAME)
            # pystray zapisuje ikonę do pliku tymczasowego i ustawia nazwę
            # asynchronicznie przez GLib.idle_add - po tym trzeba znowu
            # wskazać ikonę z motywu (inaczej panel widzi ścieżkę /tmp).
            try:
                from gi.repository import GLib
                GLib.timeout_add(150, self._reapply_indicator_icon)
            except Exception:
                pass
        except Exception:
            pass

    def _apply_appindicator_icon_once(self):
        """Ponawia ustawienie ikony z motywu tylko raz (po starcie)."""
        try:
            ind = getattr(self._icon, "_appindicator", None)
            base = self._tray_icon_theme()
            if ind is None or not base:
                return
            ind.set_icon_theme_path(base)
            ind.set_icon(self._TRAY_ICON_NAME)
        except Exception:
            pass

    def _custom_tray_icon(self):
        """Jeśli w assets podmieniono ikonę/logo (tray_icon.png, icon.ico
        albo logo.png - patrz assets/CZYTAJ_NAZWY_PLIKOW.txt), użyj jej jako
        ikony w zasobniku systemowym zamiast rysowanego programowo dzwonka.
        Uwaga: taka ikona jest statyczna - nie zmienia koloru wraz z
        malejącym pozostałym czasem, tak jak robi to domyślny dzwonek."""
        for path in (
            os.path.join(paths.ASSETS_DIR, "tray_icon.png"),
            branding.ICON_PATH,
            branding.LOGO_PATH,
        ):
            if os.path.exists(path):
                try:
                    return Image.open(path).convert("RGBA").resize((64, 64), Image.LANCZOS)
                except Exception:
                    continue
        return None

    def _bell_icon(self, pct=1.0) -> Image.Image:
        size = 64
        img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        t = 1.0 - max(0.0, min(1.0, pct))
        r = int(34  + (239 - 34)  * t)
        g = int(197 + (68  - 197) * t)
        b = int(94  + (68  - 94)  * t)
        color = (r, g, b, 255)
        d.ellipse([10,12,54,46], fill=color)
        d.rectangle([10,29,54,44], fill=color)
        d.rectangle([6,44,58,50], fill=color)
        d.rectangle([28,6,36,14], fill=color)
        d.ellipse([27,48,37,58], fill=color)
        if pct < 0.2:
            d.ellipse([44,4,60,20], fill=(239,68,68,255))
        return img

    def _title_text(self, item=None):
        if self.setup_incomplete:
            return lang.t("menu_finish_setup")
        # Konto rodzica: czas pozostały nie ma tu sensu (komputer nigdy się
        # nie blokuje) - podpowiedź przy ikonie to po prostu nazwa aplikacji.
        if self.config.is_parent():
            return lang.t("app_name")
        rem = self.timer.get_remaining_str()
        state = self.timer.get_state()
        if state == "blocked":
            return lang.t("tray_blocked")
        if state == "paused":
            return lang.t("tray_paused", t=rem)
        return lang.t("tray_remaining", t=rem)

    def _status_menu_text(self, item=None):
        # Dynamiczny tekst pierwszego (nieaktywnego) elementu menu. Na
        # Linuxie tooltip ikony (Icon.title) nie odświeża się niezawodnie,
        # więc status musi być widoczny w samym menu zasobnika. Używamy
        # minut (nie sekund), żeby menu nie było przebudowywane co sekundę
        # i nie zamykało się tuż po kliknięciu.
        try:
            if self.setup_incomplete:
                return lang.t("menu_finish_setup")
            if self.config.is_parent():
                return lang.t("app_name")
            state = self.timer.get_state()
            if state == "blocked":
                return lang.t("tray_blocked")
            rem = _fmt_hm(self.config.get_remaining_minutes())
            if state == "paused":
                return lang.t("tray_paused", t=rem)
            return lang.t("tray_remaining", t=rem)
        except Exception:
            return lang.t("app_name")

    @staticmethod
    def _safe_menu_callback(callback):
        """Nie pozwól, żeby wyjątek z akcji menu zabił pętlę pystray.

        Wcześniej wyjątek w callbacku menu (np. chwilowy błąd Tk/Bazy) mógł
        zakończyć wątek ikony; tray.run() wracał, a startup.py kończył
        proces kodem 2. Użytkownik widział „samoistne” zamknięcie aplikacji
        po kliknięciu pozycji w zasobniku. Teraz błąd jest logowany, a ikona
        i reszta aplikacji działają dalej.
        """
        def wrapped(icon=None, item=None):
            try:
                return callback(icon, item)
            except Exception as exc:
                try:
                    import debug_log
                    debug_log.log("tray_menu_callback", exc)
                except Exception:
                    pass
                return None
        return wrapped

    def run(self):
        image = self._load_icon()

        # Pierwszy element to zawsze status (nieklikalny). Dzięki temu po
        # zakończeniu konfiguracji widać w zasobniku pozostały czas, a nie
        # ciągle dawny opis - i można odświeżać go przez update_menu().
        status_item = pystray.MenuItem(
            lambda item: self._status_menu_text(), None, enabled=False)

        safe = self._safe_menu_callback
        if self.setup_incomplete:
            menu = pystray.Menu(
                status_item,
                pystray.MenuItem(
                    lambda item: lang.t("menu_finish_setup"),
                    safe(self._resume_setup)),
            )
        elif self.config.is_parent():
            # Konto rodzica: w zasobniku jest TYLKO status i Panel Rodzica -
            # wszystko (dzieci) jest widoczne wewnątrz panelu.
            menu = pystray.Menu(
                status_item,
                pystray.MenuItem(lambda item: lang.t("menu_admin"), safe(self._open_admin)),
            )
        else:
            menu = pystray.Menu(
                status_item,
                pystray.MenuItem(lambda item: lang.t("menu_admin"),  safe(self._open_admin)),
                pystray.MenuItem(lambda item: lang.t("menu_status"), safe(self._show_status)),
                pystray.MenuItem(lambda item: lang.t("menu_pause"),  safe(self._pause_usage)),
            )

        self._icon = pystray.Icon("JellyfishPC", image, lang.t("app_name"), menu=menu)
        threading.Thread(target=self._icon_loop, daemon=True).start()
        try:
            self._icon.run()
        except Exception as e:
            # NAPRAWA: wyjatek z pętli komunikatów pystray (Windows
            # backend) wcześniej zabijał proces bez żadnego śladu - ikona
            # pojawiała się w zasobniku i po chwili znikała, UI nigdy nie
            # wstawało. Logujemy przyczynę i przekazujemy wyjątek dalej,
            # żeby main() też go odnotował i zakończył proces kodem błędu
            # (Watchdog wtedy wskrzesza instancję zamiast czekać).
            try:
                import debug_log
                debug_log.log("tray_icon_loop_crash", e)
            except Exception:
                pass
            raise

    def _icon_loop(self):
        last_status = self._status_menu_text()
        last_icon_sig = None
        theme_retry = 0
        while True:
            try:
                if self._icon:
                    if self.setup_incomplete:
                        pct = 1.0
                    elif self.config.is_parent():
                        # Rodzic: ikona nie pokazuje upływu czasu (zawsze "pełna").
                        pct = 1.0
                    else:
                        lim = self.config.get_daily_limit_minutes()
                        rem = self.config.get_remaining_minutes()
                        pct = max(0.0, min(1.0, rem / lim)) if lim > 0 else 0.0
                    image = self._load_icon(pct)
                    try:
                        sig = image.tobytes()
                    except Exception:
                        sig = id(image)
                    # Ustawiaj ikonę tylko gdy naprawdę się zmieniła.
                    # Wcześniej co sekundę pystray tworzył nowy plik
                    # tymczasowy i nazwa z motywu była nadpisywana, co
                    # dawało miganie ikony w pasku FlowOS.
                    if sig != last_icon_sig:
                        last_icon_sig = sig
                        self._icon.icon = image
                        self._apply_appindicator_icon()
                    else:
                        # Po starcie pystray może jeszcze raz nadpisać ikonę
                        # plikiem tymczasowym - kilka razy upewnij się, że
                        # panel widzi ikonę z motywu.
                        if theme_retry < 5:
                            theme_retry += 1
                            self._apply_appindicator_icon()
                    self._icon.title = self._title_text()
                    # Aktualizuj menu tylko gdy zmieni się tekst statusu
                    # (w praktyce raz na minutę), nie co sekundę. Częsty
                    # update_menu() w AppIndicatorze potrafi zamknąć świeżo
                    # otwarte menu tuż po kliknięciu w ikonę.
                    status = self._status_menu_text()
                    if status != last_status:
                        try:
                            self._icon.update_menu()
                            last_status = status
                        except Exception:
                            pass
            except Exception:
                pass
            time.sleep(1)

    def _resume_setup(self, icon=None, item=None):
        restart_app()

    def _set_icon(self, win):
        branding.apply_window_icon(win)

    def _weekly_limit_rows(self, parent, current_weekly, fld, th):
        """Buduje 7 wierszy (dzień tygodnia + pole na minuty) - używane w
        popupie zmiany limitu zarówno dla urządzenia lokalnego, jak i przy
        zdalnym zarządzaniu dzieckiem z Panelu Rodzica → Dzieci. Zwraca
        słownik {klucz_dnia_tygodnia: widget_Entry}."""
        entries = {}
        for day_key in config_manager.WEEKDAY_KEYS:
            row = tk.Frame(parent, bg=th.BG)
            row.pack(fill="x", pady=3)
            tk.Label(row, text=lang.t(f"day_{day_key}"), bg=th.BG, fg=th.TEXT,
                     font=("Segoe UI", 9), width=11, anchor="w").pack(side="left")
            default_val = current_weekly.get(day_key, 120)
            e = fld(row, str(int(default_val)))
            e.pack(side="left", fill="x", expand=True, ipady=5)
            entries[day_key] = e
        return entries

    def _pause_usage(self, icon=None, item=None):
        """Przycisk „Wstrzymaj używanie” w zasobniku (tylko konto dziecka).
        Wstrzymuje licznik czasu (state=paused -> timer.run() pomija
        add_used_seconds, czyli czas NIE upływa) i pokazuje pełnoekranowy
        overlay z przyciskiem „Wznów”. Nie wymaga PINu - to dobrowolna
        przerwa dziecka, nie kara rodzica."""
        if self.config.is_parent():
            return
        # Ekran blokady ma zawsze pierwszeństwo - nawet blokada ręczna
        # („Zablokuj teraz”) ustawia timer w stan „paused”, więc bez tej
        # kontroli pauza mogła otworzyć się NAD blokadą i przechwycić kliknięcia.
        try:
            from lock_overlay import LockOverlay
            if LockOverlay._active is not None:
                return
        except Exception:
            pass
        state = self.timer.get_state()
        if state == "blocked":
            # Czas się skończył albo trwa blokada rodzica - ekran blokady ma
            # pierwszeństwo, overlay pauzy tylko by się nakładał.
            return
        if state == "paused":
            # Licznik mówi „pauza”, ale okno mogło zniknąć (błąd budowy,
            # zamknięcie przez kompozytor). Wtedy przycisk MUSI zadziałać
            # ponownie, a nie kończyć się cichym `return` na zawsze.
            from pause_overlay import PauseOverlay
            active = PauseOverlay._active
            alive = False
            if active is not None:
                try:
                    alive = bool(tk_manager.call(active._is_alive, timeout=1.5))
                except Exception:
                    alive = False
            if alive:
                try:
                    tk_manager.schedule(active._bring_to_front)
                except Exception:
                    pass
                return
            try:
                self.timer.set_paused(False)
            except Exception:
                pass
            try:
                import debug_log
                debug_log.log("pause_usage.recovered_paused_without_overlay")
            except Exception:
                pass

        from pause_overlay import show_pause_overlay

        self.timer.set_paused(True)
        remaining_str = self.timer.get_remaining_str()

        def resume_timer():
            self.timer.set_paused(False)

        def on_failed():
            try:
                import debug_log
                debug_log.log("pause_overlay_failed", "overlay nie powstał")
            except Exception:
                pass

        try:
            import debug_log
            debug_log.log("pause_usage.requested", remaining_str)
        except Exception:
            pass

        show_pause_overlay(on_resume_callback=resume_timer,
                           remaining_str=remaining_str,
                           on_failed_callback=on_failed)

    def _show_status(self, icon=None, item=None):
        def _create():
            th = Theme()
            root = tk_manager.get_root()
            win = tk_manager.create_toplevel(root)
            win.title(lang.t("status_title"))
            tk_manager.fit_window_to_screen(win, 300, 220, margin_x=32, margin_y=80)
            win.resizable(False, False)
            win.configure(bg=th.BG)
            self._set_icon(win)
            tk_manager.keep_on_top(win)

            def make_row(label, get_val, color=None):
                row = tk.Frame(win, bg=th.CARD, pady=0)
                row.pack(fill="x", padx=14, pady=3)
                tk.Label(row, text=label, bg=th.CARD, fg=th.MUTED,
                         font=("Segoe UI", 9), width=16, anchor="w").pack(
                             side="left", padx=10, pady=7)
                val_lbl = tk.Label(row, text=get_val(), bg=th.CARD,
                                   fg=color or th.TEXT,
                                   font=("Segoe UI", 10, "bold"), anchor="w")
                val_lbl.pack(side="left")
                return val_lbl

            lbl_rem  = make_row(lang.t("stat_remaining"), self.timer.get_remaining_str, "#22c55e")
            lbl_used = make_row(lang.t("stat_used"),  lambda: f"{int(self.config.get_used_minutes())} {lang.t('minutes_short')}", th.MUTED)
            lbl_lim  = make_row(lang.t("stat_limit"), lambda: f"{self.config.get('daily_limit_minutes',120)} {lang.t('minutes_short')}")

            def refresh():
                try:
                    lbl_rem.config(text=self.timer.get_remaining_str())
                    lbl_used.config(text=f"{int(self.config.get_used_minutes())} {lang.t('minutes_short')}")
                    lbl_lim.config(text=f"{self.config.get('daily_limit_minutes',120)} {lang.t('minutes_short')}")
                    win.after(1000, refresh)
                except Exception:
                    pass

            win.after(1000, refresh)

            tk.Button(win, text=lang.t("close"), command=win.destroy,
                      bg=th.ACCENT, fg="white",
                      font=("Segoe UI", 10, "bold"), relief="flat",
                      padx=24, pady=6, cursor="hand2").pack(pady=12)

        tk_manager.schedule(_create)

    def _open_admin(self, icon=None, item=None):
        # Jeśli poprzednia pauza/blokada zostawiła grab na niewidocznym oknie,
        # nowe okno panelu jest widoczne, ale nie da się w nie kliknąć ani
        # wpisać PIN-u (X11 kieruje całe wejście do okna z grabem).
        released = False
        try:
            released = tk_manager.release_stale_grab()
        except Exception:
            released = False
        if released:
            try:
                import debug_log
                debug_log.log("tray.stale_grab_released", "przed panelem admina")
            except Exception:
                pass
        try:
            import electron_panel
            if electron_panel.is_available() and electron_panel.open_panel():
                return
        except Exception:
            pass
        tk_manager.schedule(self._build_admin)

    def lock_now(self):
        """Ręczna blokada ekranu z panelu/zasobnika (główny proces).

        Wołane też przez `control_ipc` z panelu Electrona - dlatego NIE
        dotyka widgetów Tk poza `close_active_pause()`/`show_lock_overlay()`,
        które same planują pracę na wątku Tk.
        """
        try:
            from pause_overlay import close_active_pause
            close_active_pause()
        except Exception:
            pass
        try:
            self.timer.set_paused(True)
        except Exception:
            pass
        from lock_overlay import show_lock_overlay

        def on_unlock():
            try:
                self.timer.set_paused(False)
                self.timer.reset_warnings()
            except Exception:
                pass

        show_lock_overlay(self.config, on_unlock_callback=on_unlock)
        return True

    def _lock_now(self, win):
        self.lock_now()
        win.destroy()

    def _build_admin(self):
        th   = Theme()
        root = tk_manager.get_root()

        W, H_PIN = 480, 400
        win = tk_manager.create_toplevel(root)
        win.title(lang.t("admin_title"))
        tk_manager.fit_window_to_screen(win, W, H_PIN, margin_x=48, margin_y=100)
        win.resizable(False, False)
        win.configure(bg=th.BG)
        self._set_icon(win)
        tk_manager.keep_on_top(win)

        def lbl(p, txt, color=None, size=9, bold=False, anchor="w"):
            f = ("Segoe UI", size, "bold") if bold else ("Segoe UI", size)
            return tk.Label(p, text=txt, bg=p["bg"], fg=color or th.MUTED,
                            font=f, anchor=anchor)

        def fld(p, default="", show=""):
            e = tk.Entry(p, bg=th.INPUT_BG, fg=th.INPUT_FG,
                         insertbackground=th.INPUT_FG,
                         font=("Segoe UI", 12), relief="flat", bd=0,
                         show=show, highlightthickness=1,
                         highlightbackground=th.BORDER,
                         highlightcolor=th.ACCENT)
            e.insert(0, default)
            _rounded_corners(e, radius=8)
            return e

        def pin_fld(p, show="*"):
            def vcmd(P):
                return P == "" or (P.isdigit() and len(P) <= 4)
            v = (win.register(vcmd), "%P")
            e = tk.Entry(p, bg=th.INPUT_BG, fg=th.INPUT_FG,
                         insertbackground=th.INPUT_FG,
                         font=("Segoe UI", 16), relief="flat", bd=0,
                         show=show, justify="center", highlightthickness=1,
                         highlightbackground=th.BORDER,
                         highlightcolor=th.ACCENT,
                         validate="key", validatecommand=v)
            _rounded_corners(e, radius=9)
            return e

        def btn(p, txt, cmd, color=None, pady=6, enabled=True, outline=False, icon_key=None):
            # Wszystkie przyciski panelu są zaokrąglone (RoundedButton).
            return RoundedButton(
                p, txt, cmd,
                color=(color or th.ACCENT),
                parent_bg=p["bg"],
                card_bg=th.CARD,
                disabled_bg=th.DISABLED,
                muted=th.MUTED,
                border=th.BORDER,
                enabled=enabled,
                outline=outline,
                icon_key=icon_key,
                pady=pady,
            )

        def enable_when_filled(entries, button, extra_check=None):
            def check(*_):
                ok = all(e.get().strip() for e in entries)
                if ok and extra_check:
                    ok = extra_check()
                button.set_enabled(ok)
            for e in entries:
                e.bind("<KeyRelease>", check)
            check()

        def card(parent, padx=18, pady=16, bg=None):
            f = tk.Frame(parent, bg=bg or th.CARD, padx=padx, pady=pady)
            if not th.dark:
                f.configure(highlightthickness=1, highlightbackground=th.BORDER)
            # Panel Rodzica: wszystkie karty (widżety pulpitu, ustawienia,
            # wiersze dzieci, popupy) mają zaokrąglone rogi.
            _rounded_corners(f, radius=14)
            return f

        def _build_skeleton(parent):
            """Statyczny skeleton ładowania (bez animacji): zastępuje treść
            panelu, dopóki poszczególne elementy się nie zbudują/wczytają."""
            pane = tk.Frame(parent, bg=th.BG, padx=28, pady=24)
            _SkeletonBar(pane, th.BG, th.BG2, width=210, height=22,
                         radius=9).pack(anchor="w")
            _SkeletonBar(pane, th.BG, th.BG2, width=320, height=10,
                         radius=5).pack(anchor="w", pady=(10, 22))

            top = tk.Frame(pane, bg=th.BG)
            top.pack(fill="x")
            for i in range(2):
                top.columnconfigure(i, weight=1)
                c = card(top, padx=18, pady=16)
                c.grid(row=0, column=i, sticky="nsew",
                       padx=(0, 8) if i == 0 else (8, 0))
                _SkeletonBar(c, th.CARD, th.BG2, width=130, height=12,
                             radius=6).pack(anchor="w")
                _SkeletonBar(c, th.CARD, th.BG2, width=90, height=28,
                             radius=8).pack(anchor="w", pady=(14, 8))
                _SkeletonBar(c, th.CARD, th.BG2, width=170, height=10,
                             radius=5).pack(anchor="w")

            rows_card = card(pane, padx=0, pady=0)
            rows_card.pack(fill="x", pady=(16, 0))
            for i in range(3):
                row = tk.Frame(rows_card, bg=th.CARD, padx=18, pady=14)
                row.pack(fill="x")
                _SkeletonBar(row, th.CARD, th.BG2, width=150, height=12,
                             radius=6).pack(side="left")
                _SkeletonBar(row, th.CARD, th.BG2, width=64, height=12,
                             radius=6).pack(side="right")
                if i < 2:
                    tk.Frame(rows_card, bg=th.SEP, height=1).pack(
                        fill="x", padx=18)
            return pane

        def _show_startup_skeleton():
            """Skeleton całego panelu (sidebar + treść) na czas budowania"""
            sk = tk.Frame(win, bg=th.BG)
            sk.place(x=0, y=0, relwidth=1, relheight=1)

            side = tk.Frame(sk, bg=th.BG, width=230)
            side.pack(side="left", fill="y")
            side.pack_propagate(False)
            left = tk.Frame(side, bg=th.BG)
            left.pack(fill="x", padx=20, pady=26)
            _SkeletonBar(left, th.BG, th.BG2, width=130, height=16,
                         radius=8).pack(anchor="w")
            _SkeletonBar(left, th.BG, th.BG2, width=95, height=10,
                         radius=5).pack(anchor="w", pady=(12, 0))
            nav = tk.Frame(side, bg=th.BG)
            nav.pack(fill="x", padx=20, pady=(24, 0))
            for _ in range(4):
                _SkeletonBar(nav, th.BG, th.BG2, width=160, height=14,
                             radius=7).pack(anchor="w", pady=7)

            cont = tk.Frame(sk, bg=th.BG)
            cont.pack(side="left", fill="both", expand=True)
            _build_skeleton(cont).pack(fill="both", expand=True)
            return sk

        pf = tk.Frame(win, bg=th.BG)
        pf.place(x=0, y=0, relwidth=1, relheight=1)

        tk.Frame(pf, bg=th.BG, height=30).pack()

        logo_f = tk.Frame(pf, bg=th.BG)
        logo_f.pack()
        branding.get_logo_widget(logo_f, th.BG, 40).pack()
        tk.Label(logo_f, text=lang.t("app_name"), bg=th.BG, fg=th.TEXT,
                 font=("Segoe UI", 14, "bold")).pack(pady=(4, 2))
        tk.Label(logo_f, text=lang.t("admin_title"), bg=th.BG, fg=th.MUTED,
                 font=("Segoe UI", 9)).pack()

        tk.Frame(pf, bg=th.BG, height=20).pack()

        pc = card(pf, padx=40, pady=24)
        pc.pack(padx=60, fill="x")

        lbl(pc, lang.t("admin_pin_label"), th.MUTED, 9).pack(anchor="w", pady=(0, 4))
        pvar = tk.StringVar()
        pe = pin_fld(pc)
        pe["textvariable"] = pvar
        pe.pack(fill="x", ipady=10)
        pe.focus_set()

        # Okno tworzone z procesu w zasobniku często NIE dostaje fokusu od
        # kompozytora (KWin blokuje „kradzież fokusu”). Wtedy widać pole PIN,
        # ale klikanie w nie nic nie robi, bo okno nie jest aktywne.
        # Dlatego: (1) wymuszamy fokus po pokazaniu okna, (2) kliknięcie
        # w dowolne miejsce karty PIN ustawia kursor w polu.
        pin_screen_active = {"v": True}

        def _focus_pin_entry():
            if not pin_screen_active["v"]:
                return
            try:
                if not win.winfo_exists():
                    return
                win.lift()
                win.focus_force()
                pe.focus_set()
            except Exception:
                pass

        def _focus_pin_soon(attempt=0):
            _focus_pin_entry()
            if attempt < 3:
                try:
                    win.after(200, lambda: _focus_pin_soon(attempt + 1))
                except Exception:
                    pass

        for _w in (pc, pf, win):
            try:
                _w.bind("<Button-1>", lambda e: _focus_pin_entry(), add="+")
            except Exception:
                pass
        try:
            win.after(120, _focus_pin_soon)
        except Exception:
            pass

        errl = tk.Label(pc, text="", bg=th.CARD, fg=th.RED,
                        font=("Segoe UI", 9))
        errl.pack(pady=(5, 0))
        if not self.config.has_pin():
            note = ("admin_first_pin" if self.config.is_parent()
                    else "admin_pin_parent_only")
            errl.config(text=lang.t(note), fg=th.MUTED)

        def set_admin_locked(seconds):
            try:
                pe.config(state="disabled")
                enter_btn.config(state="disabled")
            except Exception:
                pass

            def reenable():
                try:
                    pe.config(state="normal")
                    enter_btn.config(state="normal")
                    pe.focus_set()
                except Exception:
                    pass
            try:
                win.after(max(1, int(seconds)) * 1000, reenable)
            except Exception:
                pass

        def enter_panel():
            pin_screen_active["v"] = False
            pf.destroy()
            tk_manager.fit_window_to_screen(win, 1020, 680,
                                            margin_x=60, margin_y=100)
            startup_skel = _show_startup_skeleton()

            def _enter_panel():
                try:
                    startup_skel.destroy()
                except Exception:
                    pass
                _build_shell()

            win.after(60, _enter_panel)

        def verify(event=None):
            pin = pvar.get().strip()
            if not pin:
                return

            if not self.config.has_pin():
                # Pierwszy PIN może ustawić WYŁĄCZNIE konto rodzica. Inaczej
                # dziecko na koncie z brakiem PIN-u mogło wejść do panelu,
                # wpisać własny PIN i przejąć kontrolę nad komputerem.
                if not self.config.is_parent():
                    errl.config(text=lang.t("admin_pin_parent_only"), fg=th.RED)
                    pvar.set("")
                    return
                ok_pin, _ = self.config.validate_pin(pin)
                if not ok_pin:
                    errl.config(text=lang.t("err_pin_digits"), fg=th.RED)
                    pvar.set("")
                    pe.focus_set()
                    return
                try:
                    self.config.set_pin(pin)
                except Exception as ex:
                    errl.config(
                        text=lang.t("pin_save_failed", error=str(ex)[:120]),
                        fg=th.RED)
                    return
                enter_panel()
                return

            try:
                result_fn = getattr(self.config, "verify_pin_result", None)
                if result_fn is not None:
                    ok, locked = result_fn(pin)
                else:
                    ok, locked = self.config.verify_pin(pin), 0
            except Exception:
                ok, locked = False, 0

            if ok:
                enter_panel()
            elif locked and int(locked) > 0:
                errl.config(text=lang.t("admin_pin_locked", s=int(locked)), fg=th.RED)
                pvar.set("")
                set_admin_locked(int(locked))
            else:
                errl.config(text=lang.t("admin_wrong_pin"), fg=th.RED)
                pvar.set("")
                pe.focus_set()

        pe.bind("<Return>", verify)
        tk.Frame(pc, bg=th.CARD, height=14).pack()
        enter_btn = btn(pc, lang.t("admin_enter"), verify, th.ACCENT, pady=12, enabled=False)
        enter_btn.pack(fill="x", ipady=6)
        enable_when_filled([pe], enter_btn)

        def _popup(title, width, height, build):
            p = tk.Frame(win, bg=th.BG)
            p.place(relx=0, rely=0, relwidth=1, relheight=1)
            p.lift()
            body = card(p, padx=24, pady=22)
            try:
                avail_h = max(260, win.winfo_height() - 48)
                avail_w = max(260, win.winfo_width() - 48)
            except tk.TclError:
                avail_h, avail_w = 640, W
            body.place(
                relx=0.5, rely=0.5, anchor="center",
                width=min(width + 48, avail_w),
                height=min(height + 68, avail_h),
            )
            body.pack_propagate(False)
            header = tk.Frame(body, bg=th.CARD)
            header.pack(fill="x", pady=(0, 14))
            tk.Label(header, text=title, bg=th.CARD, fg=th.TEXT,
                     font=("Segoe UI", 13, "bold"), anchor="w").pack(side="left")
            close_btn = tk.Label(
                header, text="\u00d7", bg=th.CARD, fg=th.MUTED,
                font=("Segoe UI", 16, "bold"), cursor="hand2",
            )
            close_btn.pack(side="right", padx=(8, 0))
            close_btn.bind("<Button-1>", lambda _event: p.destroy())
            build(p, body)
            return p

        def _build_shell():
            body_root = tk.Frame(win, bg=th.BG)
            body_root.pack(fill="both", expand=True)

            sidebar = tk.Frame(body_root, bg=th.BG, width=230)
            sidebar.pack(side="left", fill="y")
            sidebar.pack_propagate(False)

            content = tk.Frame(body_root, bg=th.BG)
            content.pack(side="left", fill="both", expand=True)

            tk.Frame(sidebar, bg=th.BG, height=26).pack()
            top_row = tk.Frame(sidebar, bg=th.BG)
            top_row.pack(fill="x", padx=20)
            branding.get_logo_widget(top_row, th.BG, 40).pack(side="left")
            name_col = tk.Frame(top_row, bg=th.BG)
            name_col.pack(side="left", padx=(10, 0))
            tk.Label(name_col, text=lang.t("app_name").split(" ")[0], bg=th.BG,
                    fg=th.TEXT, font=("Segoe UI", 13, "bold"), anchor="w").pack(anchor="w")
            tk.Label(name_col, text="Parental Controls", bg=th.BG, fg=th.MUTED,
                    font=("Segoe UI", 8), anchor="w").pack(anchor="w")

            tk.Frame(sidebar, bg=th.BG, height=20).pack()

            nav_f = tk.Frame(sidebar, bg=th.BG)
            nav_f.pack(fill="x", padx=14)

            nav_labels = {}

            def add_nav_item(key, icon_key, text):
                nav_lbl = branding.make_icon_label(
                    nav_f, icon_key, text, bg=th.BG, fg=th.MUTED,
                    font=("Segoe UI", 10, "bold"), anchor="w",
                    padx=12, pady=9, cursor="hand2")
                nav_lbl.pack(fill="x", pady=(4, 0) if key != "panel" else 0)
                nav_labels[key] = nav_lbl
                return nav_lbl

            add_nav_item("panel", "nav_panel", lang.t("nav_panel"))

            if not self.config.is_skipped():
                add_nav_item("children", "children", lang.t("nav_children"))
                add_nav_item("facts", "nav_facts", lang.t("nav_facts"))
                add_nav_item("devices", "nav_devices", lang.t("nav_devices"))
                add_nav_item("licenses", "scroll", lang.t("nav_licenses"))

            foot = tk.Frame(sidebar, bg=th.BG)
            foot.pack(side="bottom", fill="x", padx=20, pady=18)
            tk.Label(foot, text=lang.t("app_name"), bg=th.BG, fg=th.MUTED,
                     font=("Segoe UI", 8), anchor="w").pack(anchor="w")
            tk.Label(foot, text=lang.t("version_label", v=APP_VERSION), bg=th.BG,
                     fg=th.MUTED, font=("Segoe UI", 8), anchor="w").pack(anchor="w", pady=(2, 8))
            # UWAGA: celowo NIE MA TU przycisku "Wyłącz program" - Panel
            # Rodzica pokazuje ustawienia, ale nie może służyć do ubicia
            # całej aplikacji (dziecko znające PIN mogłoby inaczej wyłączyć
            # sobie kontrolę rodzicielską jednym kliknięciem). Jeśli
            # rodzic naprawdę chce zatrzymać program, może to zrobić przez
            # Menedżera Zadań (na koncie administratora) albo usuwając
            # zaplanowane zadanie autostartu.

            # Panel Rodzica/Ustawień jest teraz podzielony na osobne
            # "karty" (sekcje) - Panel / Dzieci / Ciekawostki / Appwrite / Licencje -
            # z których widoczna jest zawsze tylko JEDNA naraz (pokazywana
            # po kliknięciu w menu boczne). make_scroll_pad tworzy taką
            # samodzielną, przewijaną "kartę" (canvas + scrollbar + płynny
            # scroll), section_frames trzyma je wszystkie razem, żeby
            # switch_section mogło chować/pokazywać właściwą.
            section_frames = {}
            section_builders = {}

            def make_scroll_pad(parent):
                outer = tk.Frame(parent, bg=th.BG)

                c = tk.Canvas(outer, bg=th.BG, highlightthickness=0)
                s = tk.Scrollbar(outer, orient="vertical", command=c.yview)
                c.configure(yscrollcommand=s.set)
                s.pack(side="right", fill="y")
                c.pack(side="left", fill="both", expand=True)

                p = tk.Frame(c, bg=th.BG)
                p_win = c.create_window((0, 0), window=p, anchor="nw")
                # Region przewijania nigdy niższy niż okno - brak „pustej
                # strefy” nad treścią w krótkich sekcjach (np. Appwrite).
                scroll_utils.fit_scrollregion(c, p, p_win)

                # Płynny scroll kółkiem myszy, działający wszędzie w tej
                # karcie (nad dowolnym widgetem), nie tylko nad samym
                # paskiem/tłem canvasu - patrz scroll_utils.py.
                scroll_utils.bind_smooth_scroll(c, win)

                p.configure(padx=28, pady=26)
                return outer, p

            def switch_section(key):
                # Bez animacji i bez migotania: sekcja budowana jest od razu
                # (skeleton tylko przy starcie panelu, nie przy każdej
                # zmianie karty), więc layout zmienia się dokładnie raz.
                target = section_frames.get(key)
                if target is None and key in section_builders:
                    try:
                        target = section_builders[key]()
                    except Exception:
                        import traceback
                        traceback.print_exc()
                        return
                    section_frames[key] = target
                for frame in section_frames.values():
                    if frame is not target:
                        try:
                            frame.pack_forget()
                        except Exception:
                            pass
                if target is not None:
                    target.pack(fill="both", expand=True)

                for k, nav_lbl in nav_labels.items():
                    active = (k == key)
                    try:
                        nav_lbl.configure(
                            bg=(th.ACCENT_SOFT if active else th.BG),
                            fg=(th.ACCENT_SOFT_FG if active else th.MUTED))
                        branding.recolor_icon(
                            nav_lbl, th.ACCENT_SOFT_FG if active else th.MUTED)
                    except Exception:
                        pass

            scroll_outer, pad = make_scroll_pad(content)
            section_frames["panel"] = scroll_outer

            tk.Label(pad, text=lang.t("panel_title"), bg=th.BG, fg=th.TEXT,
                     font=("Segoe UI", 19, "bold"), anchor="w").pack(fill="x")
            tk.Label(pad, text=lang.t("panel_subtitle"), bg=th.BG, fg=th.MUTED,
                     font=("Segoe UI", 10), anchor="w").pack(fill="x", pady=(2, 18))

            top_cards = tk.Frame(pad, bg=th.BG)
            top_cards.columnconfigure(0, weight=1)
            top_cards.columnconfigure(1, weight=1)

            if self.config.is_parent():
                # WYMAGANIE: Panel Rodzica nie pokazuje już jednego,
                # "wspólnego" czasu na górze ekranu (to były de facto
                # statystyki konta RODZICA, mylące - sugerowały jeden,
                # globalny licznik czasu). Czas każdego dziecka jest teraz
                # widoczny WYŁĄCZNIE po rozwinięciu tego konkretnego dziecka
                # w sekcji „Dzieci” poniżej.
                def refresh_remaining():
                    pass

                intro_card = card(pad)
                intro_card.pack(fill="x")
                branding.make_icon_label(intro_card, "family", lang.t("parent_panel_intro_title"),
                         bg=th.CARD, fg=th.TEXT, font=("Segoe UI", 12, "bold"),
                         anchor="w").pack(fill="x")
                tk.Label(intro_card, text=lang.t("parent_panel_intro_body"),
                         bg=th.CARD, fg=th.MUTED, font=("Segoe UI", 9),
                         wraplength=640, justify="left", anchor="w").pack(
                             fill="x", pady=(8, 0))
                tk.Frame(pad, bg=th.BG, height=18).pack()

                # Położenie popupów: podgląd do przeciągnięcia, zapis
                # położenia na stałe i powrót do domyślnego.
                pp_card = card(pad)
                pp_card.pack(fill="x")
                branding.make_icon_label(
                    pp_card, "app-window", lang.t("popup_position_title"),
                    bg=th.CARD, fg=th.TEXT, font=("Segoe UI", 11, "bold"),
                    anchor="w").pack(fill="x")
                tk.Label(pp_card, text=lang.t("popup_position_desc"),
                         bg=th.CARD, fg=th.MUTED, font=("Segoe UI", 9),
                         wraplength=600, justify="left", anchor="w").pack(
                             fill="x", pady=(6, 8))

                pp_now = shared_settings.get_popup_position()
                pp_state = {"fx": float(pp_now["fx"]), "fy": float(pp_now["fy"])}
                pp_draft = {"fx": pp_state["fx"], "fy": pp_state["fy"]}
                pp_canvas = tk.Canvas(pp_card, height=190, bg="#0f172a",
                                      highlightthickness=0, cursor="fleur")
                pp_canvas.pack(fill="x")
                pp_status = tk.Label(pp_card, text="", bg=th.CARD, fg=th.ACCENT,
                                     font=("Segoe UI", 8), anchor="w")
                pp_status.pack(fill="x", pady=(6, 0))

                PP_W, PP_H = 190, 36
                pp_drag = {"active": False, "dx": 0, "dy": 0}

                def pp_geom():
                    cw = max(1, pp_canvas.winfo_width())
                    ch = max(1, pp_canvas.winfo_height())
                    m = 4
                    w = min(PP_W, max(80, cw - 2 * m))
                    h = min(PP_H, max(24, ch - 2 * m))
                    x = pp_draft["fx"] * cw - w / 2
                    y = pp_draft["fy"] * ch - h / 2
                    x = max(m, min(cw - w - m, x))
                    y = max(m, min(ch - h - m, y))
                    return cw, ch, w, h, x, y

                def pp_draw():
                    cw, ch, w, h, x, y = pp_geom()
                    pp_canvas.delete("all")
                    pts = [x + 12, y, x + w - 12, y, x + w, y,
                           x + w, y + 12, x + w, y + h - 12, x + w, y + h,
                           x + w - 12, y + h, x + 12, y + h, x, y + h,
                           x, y + h - 12, x, y + 12, x, y]
                    pp_canvas.create_polygon(
                        pts, smooth=True, fill="#1e1e2e", outline="#22c55e",
                        width=2)
                    pp_canvas.create_text(
                        x + w / 2, y + h / 2,
                        text=lang.t("popup_position_preview"),
                        fill="#ffffff", font=("Segoe UI", 9, "bold"))
                    pp_canvas.create_text(
                        10, 10, anchor="nw",
                        text=lang.t("popup_position_hint"),
                        fill="#94a3b8", font=("Segoe UI", 8, "bold"))

                def pp_on_press(e):
                    _cw, _ch, w, h, x, y = pp_geom()
                    if x <= e.x <= x + w and y <= e.y <= y + h:
                        pp_drag.update(active=True,
                                       dx=e.x - x, dy=e.y - y)

                def pp_on_motion(e):
                    if not pp_drag["active"]:
                        return
                    cw = max(1, pp_canvas.winfo_width())
                    ch = max(1, pp_canvas.winfo_height())
                    m = 4
                    w = min(PP_W, max(80, cw - 2 * m))
                    h = min(PP_H, max(24, ch - 2 * m))
                    x = max(m, min(cw - w - m, e.x - pp_drag["dx"]))
                    y = max(m, min(ch - h - m, e.y - pp_drag["dy"]))
                    pp_draft["fx"] = max(0.0, min(1.0, (x + w / 2) / cw))
                    pp_draft["fy"] = max(0.0, min(1.0, (y + h / 2) / ch))
                    pp_status.config(text="")
                    pp_draw()

                def pp_on_release(_e=None):
                    pp_drag["active"] = False

                pp_canvas.bind("<ButtonPress-1>", pp_on_press)
                pp_canvas.bind("<B1-Motion>", pp_on_motion)
                pp_canvas.bind("<ButtonRelease-1>", pp_on_release)
                pp_canvas.bind("<Configure>", lambda _e: pp_draw())

                def pp_save():
                    _cw, _ch, w, h, x, y = pp_geom()
                    cw = max(1, pp_canvas.winfo_width())
                    ch = max(1, pp_canvas.winfo_height())
                    pp_draft["fx"] = max(0.0, min(1.0, (x + w / 2) / cw))
                    pp_draft["fy"] = max(0.0, min(1.0, (y + h / 2) / ch))
                    try:
                        saved = shared_settings.set_popup_position(
                            pp_draft["fx"], pp_draft["fy"])
                        pp_state.update(fx=float(saved["fx"]),
                                        fy=float(saved["fy"]))
                        pp_status.config(text=lang.t("popup_position_saved"))
                    except Exception as ex:
                        pp_status.config(text=str(ex)[:120])

                def pp_reset():
                    try:
                        saved = shared_settings.reset_popup_position()
                        pp_state.update(fx=float(saved["fx"]),
                                        fy=float(saved["fy"]))
                        pp_draft.update(fx=pp_state["fx"], fy=pp_state["fy"])
                        pp_status.config(
                            text=lang.t("popup_position_reset_done"))
                        pp_draw()
                    except Exception as ex:
                        pp_status.config(text=str(ex)[:120])

                pp_row = tk.Frame(pp_card, bg=th.CARD)
                pp_row.pack(fill="x", pady=(8, 0))
                btn(pp_row, lang.t("popup_position_reset"), pp_reset, th.ACCENT,
                    outline=True).pack(side="left", ipadx=8, ipady=6)
                btn(pp_row, lang.t("popup_position_save"), pp_save, th.ACCENT).pack(
                    side="right", ipadx=8, ipady=6)

                tk.Frame(pad, bg=th.BG, height=18).pack()
            else:
                top_cards.pack(fill="x")

                rem_card = card(top_cards)
                rem_card.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
                lim_card = card(top_cards)
                lim_card.grid(row=0, column=1, sticky="nsew", padx=(8, 0))

                rem_head = tk.Frame(rem_card, bg=th.CARD)
                rem_head.pack(fill="x")
                branding.get_icon_widget(rem_head, "clock", th.CARD, size=14, font_size=12).pack(side="left")
                tk.Label(rem_head, text=lang.t("card_remaining_title"), bg=th.CARD,
                         fg=th.TEXT, font=("Segoe UI", 12, "bold")).pack(side="left", padx=(8, 0))

                tk.Frame(rem_card, bg=th.CARD, height=14).pack()
                rem_val = tk.Label(rem_card, text=_fmt_hhmm(self.config.get_remaining_minutes()),
                                   bg=th.CARD, fg=th.TEXT, font=("Segoe UI", 30, "bold"))
                rem_val.pack()
                tk.Label(rem_card, text=lang.t("hm_unit"), bg=th.CARD, fg=th.MUTED,
                         font=("Segoe UI", 8)).pack(pady=(0, 12))

                _last_time_text = {"rem": None, "lim": None}

                def refresh_remaining():
                    # Aktualizuj etykiety tylko gdy zmieni sie zaokraglona
                    # wartosc - brak migania i zbednych przerysowan co sekunde.
                    try:
                        rem_text = _fmt_hhmm(self.config.get_remaining_minutes())
                    except Exception:
                        return
                    if rem_text != _last_time_text["rem"]:
                        _last_time_text["rem"] = rem_text
                        try:
                            rem_val.config(text=rem_text)
                        except Exception:
                            pass
                    try:
                        lim_text = _fmt_hhmm(
                            self.config.get("daily_limit_minutes", 120))
                    except Exception:
                        return
                    if lim_text != _last_time_text["lim"]:
                        _last_time_text["lim"] = lim_text
                        try:
                            lim_val.config(text=lim_text)
                        except Exception:
                            pass

                def open_add_time_popup():
                    def build(p, body):
                        lbl(body, lang.t("add_min_label"), size=9).pack(anchor="w", pady=(0, 4))
                        add_e = fld(body, "30")
                        add_e.pack(fill="x", ipady=8)
                        tk.Frame(body, bg=th.BG, height=10).pack()

                        def save_add():
                            try:
                                n = int(add_e.get())
                                if n <= 0: raise ValueError()
                            except Exception:
                                messagebox.showerror(lang.t("error"), lang.t("err_positive"), parent=p)
                                return
                            self.config.add_extra_minutes(n)
                            self.timer.reset_warnings()
                            refresh_remaining()
                            # NAPRAWA: zmiana czasu w Panelu Rodzica musi trafić
                            # do bazy NATYCHMIAST, zamiast czekać do 60 s
                            # (state_interval) na kolejny cykl synchronizacji.
                            appwrite_client.push_state_now(self.config)
                            p.destroy()

                        add_btn = btn(body, lang.t("btn_add_time"), save_add, th.GREEN, enabled=False, icon_key="add")
                        add_btn.pack(fill="x", ipady=8)
                        enable_when_filled([add_e], add_btn)

                        tk.Frame(body, bg=th.SEP, height=1).pack(fill="x", pady=16)

                        lbl(body, lang.t("remove_min_label"), size=9).pack(anchor="w", pady=(0, 4))
                        rem_e = fld(body, "30")
                        rem_e.pack(fill="x", ipady=8)
                        tk.Frame(body, bg=th.BG, height=10).pack()

                        def save_remove():
                            try:
                                n = int(rem_e.get())
                                if n <= 0: raise ValueError()
                            except Exception:
                                messagebox.showerror(lang.t("error"), lang.t("err_positive"), parent=p)
                                return
                            self.config.remove_minutes(n)
                            self.timer.reset_warnings()
                            refresh_remaining()
                            # NAPRAWA: patrz komentarz przy save_add() wyżej.
                            appwrite_client.push_state_now(self.config)
                            p.destroy()

                        rem_btn = btn(body, lang.t("btn_remove_time"), save_remove, th.RED, enabled=False)
                        rem_btn.pack(fill="x", ipady=8)
                        enable_when_filled([rem_e], rem_btn)

                        add_e.focus_set()

                    _popup(lang.t("add_min_label"), 320, 400, build)

                add_row = tk.Frame(rem_card, bg=th.CARD)
                add_row.pack(fill="x")
                btn(add_row, lang.t("btn_add_time"), open_add_time_popup, th.ACCENT, icon_key="add").pack(
                    fill="x", ipady=9)

                # Konto rodzica nigdy nie jest blokowane, więc przycisk
                # "Zablokuj teraz" dotyczy tylko konta dziecka (a ta cała
                # gałąź już i tak dotyczy tylko konta dziecka).
                tk.Frame(rem_card, bg=th.CARD, height=8).pack()
                lock_row = tk.Frame(rem_card, bg=th.CARD)
                lock_row.pack(fill="x")
                btn(lock_row, lang.t("btn_lock_pill"),
                    lambda: self._lock_now(win), "#dc2626", icon_key="lock").pack(fill="x", ipady=9)

                tk.Frame(rem_card, bg=th.CARD, height=14).pack()
                tk.Frame(rem_card, bg=th.SEP, height=1).pack(fill="x")
                tk.Label(rem_card, text=lang.t("remaining_caption"), bg=th.CARD, fg=th.MUTED,
                         font=("Segoe UI", 8), wraplength=320, justify="left", anchor="w").pack(
                             fill="x", pady=(10, 0))

                lim_head = tk.Frame(lim_card, bg=th.CARD)
                lim_head.pack(fill="x")
                branding.get_icon_widget(lim_head, "calendar", th.CARD, size=14, font_size=12).pack(side="left")
                tk.Label(lim_head, text=lang.t("card_limit_title"), bg=th.CARD,
                         fg=th.TEXT, font=("Segoe UI", 12, "bold")).pack(side="left", padx=(8, 0))

                tk.Label(lim_card, text=lang.t("limit_desc"), bg=th.CARD, fg=th.MUTED,
                         font=("Segoe UI", 8), wraplength=320, justify="left", anchor="w").pack(
                             fill="x", pady=(8, 14))

                lim_box = tk.Frame(lim_card, bg=th.INPUT_BG, highlightthickness=1,
                                   highlightbackground=th.BORDER)
                lim_box.pack(fill="x", ipady=10)
                _rounded_corners(lim_box, radius=12)
                lim_val = tk.Label(lim_box, text=_fmt_hhmm(self.config.get("daily_limit_minutes", 120)),
                                   bg=th.INPUT_BG, fg=th.TEXT, font=("Segoe UI", 22, "bold"))
                lim_val.pack(padx=16)

                tk.Label(lim_card, text=lang.t("hm_unit"), bg=th.CARD, fg=th.MUTED,
                         font=("Segoe UI", 8)).pack(pady=(4, 14))

                def open_limit_popup():
                    def build(p, body):
                        lbl(body, lang.t("weekly_limits_desc"), size=8).pack(
                            anchor="w", pady=(0, 10))

                        current_weekly = self.config.get_weekly_limits()
                        entries = self._weekly_limit_rows(body, current_weekly, fld, th)

                        tk.Frame(body, bg=th.BG, height=12).pack()

                        def save():
                            new_vals = {}
                            try:
                                for day_key, e in entries.items():
                                    n = int(e.get())
                                    if n < 0:
                                        raise ValueError()
                                    new_vals[day_key] = n
                            except Exception:
                                messagebox.showerror(lang.t("error"), lang.t("err_nonneg"), parent=p)
                                return

                            self.config.set_weekly_limits(new_vals)
                            self.timer.reset_warnings()
                            lim_val.config(text=_fmt_hhmm(self.config.get("daily_limit_minutes", 120)))

                            # Wypchnij zmianę do bazy od razu (jeśli
                            # skonfigurowana), zamiast czekać na kolejny cykl
                            # synchronizacji w tle.
                            appwrite_client.push_state_now(self.config)

                            p.destroy()

                        save_btn = btn(body, lang.t("btn_save_limit"), save, th.ACCENT, enabled=False)
                        save_btn.pack(fill="x", ipady=8)
                        enable_when_filled(list(entries.values()), save_btn)

                    _popup(lang.t("popup_weekly_limits"), 340, 470, build)

                save_row = tk.Frame(lim_card, bg=th.CARD)
                save_row.pack(fill="x")
                btn(save_row, lang.t("btn_change_limit"), open_limit_popup, th.ACCENT).pack(
                    fill="x", ipady=9)

            tk.Frame(pad, bg=th.BG, height=18).pack()

            settings_card = card(pad, padx=0, pady=0)
            settings_card.pack(fill="x")

            def settings_row(icon_key, label_text, right_builder, last=False):
                row = tk.Frame(settings_card, bg=th.CARD, padx=18, pady=14)
                row.pack(fill="x")
                left = tk.Frame(row, bg=th.CARD)
                left.pack(side="left")
                branding.get_icon_widget(left, icon_key, th.CARD, size=14, font_size=12).pack(side="left")
                tk.Label(left, text=label_text, bg=th.CARD, fg=th.TEXT,
                        font=("Segoe UI", 10, "bold")).pack(side="left", padx=(10, 0))

                right = tk.Frame(row, bg=th.CARD)
                right.pack(side="right")
                right_builder(right)

                tk.Label(row, text="›", bg=th.CARD, fg=th.MUTED,
                         font=("Segoe UI", 13)).pack(side="right", padx=(14, 0))

                if not last:
                    tk.Frame(settings_card, bg=th.SEP, height=1).pack(fill="x", padx=18)

            def build_lang_row(right):
                names = list(lang.LANGUAGES.values())
                codes = list(lang.LANGUAGES.keys())
                cb = ttk.Combobox(right, values=names, state="readonly",
                                  width=12, font=("Segoe UI", 9))
                cb.set(lang.LANGUAGES.get(lang.get_lang(), names[0]))
                cb.pack()

                def on_pick(event=None):
                    idx = names.index(cb.get())
                    chosen = codes[idx]
                    lang.set_lang(chosen)
                    self.config.set_language(chosen)
                    messagebox.showinfo(lang.t("ok"), lang.t("ok_lang"), parent=win)

                cb.bind("<<ComboboxSelected>>", on_pick)

            def build_pin_row(right):
                def open_pin_popup():
                    def build(p, body):
                        has_pin = self.config.has_pin()
                        op = None
                        if has_pin:
                            lbl(body, lang.t("old_pin"), size=8).pack(anchor="w", pady=(0, 3))
                            op = pin_fld(body); op.pack(fill="x", ipady=11)
                            tk.Frame(body, bg=th.BG, height=8).pack()
                        else:
                            # Bez ustawionego PIN-u nie ma czego weryfikować -
                            # pokazujemy wyjaśnienie zamiast pola "Stary PIN".
                            tk.Label(body, text=lang.t("pin_not_set_hint"),
                                     bg=th.CARD, fg=th.MUTED,
                                     font=("Segoe UI", 9), wraplength=300,
                                     justify="left").pack(anchor="w", pady=(0, 10))
                        lbl(body, lang.t("new_pin"), size=8).pack(anchor="w", pady=(0, 3))
                        np_ = pin_fld(body); np_.pack(fill="x", ipady=11)
                        tk.Frame(body, bg=th.BG, height=8).pack()
                        lbl(body, lang.t("repeat_pin"), size=8).pack(anchor="w", pady=(0, 3))
                        np2 = pin_fld(body); np2.pack(fill="x", ipady=11)
                        tk.Frame(body, bg=th.BG, height=12).pack()

                        def save():
                            o = op.get() if op is not None else ""
                            n, n2 = np_.get(), np2.get()
                            if has_pin and not self.config.verify_pin(o):
                                messagebox.showerror(lang.t("error"), lang.t("err_old_pin"), parent=p); return
                            if n != n2:
                                messagebox.showerror(lang.t("error"), lang.t("err_pin_mismatch"), parent=p); return
                            ok_p, _ = self.config.validate_pin(n)
                            if not ok_p:
                                messagebox.showerror(lang.t("error"), lang.t("err_pin_digits"), parent=p); return
                            try:
                                self.config.set_pin(n)
                            except Exception as ex:
                                messagebox.showerror(
                                    lang.t("error"),
                                    lang.t("pin_save_failed", error=str(ex)[:120]),
                                    parent=p)
                                return
                            messagebox.showinfo(lang.t("ok"), lang.t("ok_pin_changed"), parent=p)
                            p.destroy()

                        save_btn = btn(body, lang.t("btn_change_pin"), save, th.PURPLE,
                                       pady=10, enabled=False)
                        save_btn.pack(fill="x", ipady=10)
                        req = [np_, np2] if op is None else [op, np_, np2]
                        enable_when_filled(req, save_btn)

                    _popup(lang.t("popup_change_pin"), 340, 372, build)

                btn(right, lang.t("btn_change_pin"), open_pin_popup, th.ACCENT, outline=True).pack(
                    ipadx=10, ipady=4)

            def build_device_row(right):
                sid = self.config.sid

                def current_device_id():
                    acc = accounts_store.get_account(sid) if sid else None
                    return (acc or {}).get("device_id") or self.config.username

                name_lbl = tk.Label(right, text=current_device_id(),
                                    bg=th.CARD, fg=th.MUTED, font=("Segoe UI", 9))
                name_lbl.pack(side="left", padx=(0, 10))

                def open_device_popup():
                    def build(p, body):
                        lbl(body, lang.t("device_name_field"), size=8).pack(anchor="w", pady=(0, 3))
                        e = fld(body, current_device_id())
                        e.pack(fill="x", ipady=8)
                        tk.Frame(body, bg=th.BG, height=12).pack()

                        def save():
                            val = e.get().strip()
                            old_id = current_device_id()
                            if not val or " " in val:
                                messagebox.showerror(lang.t("error"), lang.t("err_positive"), parent=p); return
                            if val == old_id:
                                p.destroy(); return
                            if accounts_store.device_id_taken(val, exclude_sid=sid):
                                messagebox.showerror(lang.t("error"), lang.t("err_device_taken_local"), parent=p); return
                            if appwrite_client.is_configured():
                                fb_url = appwrite_client._load_config().get("project_url", "")
                                if fb_url and appwrite_client.check_device_exists(fb_url, val):
                                    messagebox.showerror(lang.t("error"), lang.t("err_device_taken_remote"), parent=p); return
                            # Migracja w Appwrite: kopiujemy cały dotychczasowy
                            # rekord dziecka pod nową nazwę i dopiero potem
                            # kasujemy stary wpis - żadne dane (czas, stan,
                            # komendy) nie giną przy zmianie nazwy.
                            if not appwrite_client.rename_child(old_id, val):
                                messagebox.showerror(lang.t("error"), lang.t("err_rename_failed"), parent=p); return
                            accounts_store.set_account(
                                sid, self.config.get_role(),
                                username=self.config.username, device_id=val,
                                display_name=self.config.get_display_name(),
                            )
                            appwrite_client._config = None
                            name_lbl.config(text=val)
                            messagebox.showinfo(lang.t("ok"), lang.t("ok_child_renamed"), parent=p)
                            p.destroy()

                        save_btn = btn(body, lang.t("btn_change"), save, th.ACCENT, enabled=False)
                        save_btn.pack(fill="x", ipady=8)
                        enable_when_filled([e], save_btn, extra_check=lambda: " " not in e.get())

                    _popup(lang.t("popup_change_device"), 340, 210, build)

                btn(right, lang.t("btn_change"), open_device_popup, th.ACCENT, outline=True).pack(
                    ipadx=10, ipady=4)

            def build_role_row(right):
                """Pozwala zmienić rolę (rodzic/dziecko) przypisaną TEMU
                kontu Windows (self.config.sid) - bez tego jedynym sposobem
                na poprawienie błędnie ustawionej roli po kreatorze było
                ręczne edytowanie config/accounts.json. Zmiana zapisuje się
                od razu w accounts_store (i lokalnie w profilu konta), ale
                menu w zasobniku (inne dla rodzica i dziecka) jest budowane
                tylko raz przy starcie - dlatego po zapisaniu proponujemy
                restart aplikacji (patrz restart_app)."""
                sid = self.config.sid
                username = self.config.username

                def role_label():
                    r = self.config.get_role()
                    if r == "parent":
                        return lang.t("role_parent")
                    if r == "skipped":
                        return lang.t("role_skipped")
                    return lang.t("role_child")

                current_lbl = tk.Label(right, text=role_label(),
                                       bg=th.CARD, fg=th.MUTED, font=("Segoe UI", 9))
                current_lbl.pack(side="left", padx=(0, 10))

                def open_role_popup():
                    current_role = self.config.get_role()

                    def build(p, body):
                        desc = lbl(body, lang.t("role_change_desc"), size=9)
                        desc.config(wraplength=300, justify="left")
                        desc.pack(anchor="w", pady=(0, 14))

                        selected = {"role": None}
                        admin_ack = {"value": False}
                        warn_lbl = tk.Label(body, text="", bg=th.BG, fg=th.RED,
                                            font=("Segoe UI", 8), wraplength=280,
                                            justify="left")
                        remove_holder = tk.Frame(body, bg=th.BG)
                        dev_wrap = tk.Frame(body, bg=th.BG)
                        dev_e = {"widget": None}
                        err_lbl = tk.Label(body, text="", bg=th.BG, fg=th.RED,
                                           font=("Segoe UI", 9))

                        def build_device_field():
                            for w in dev_wrap.winfo_children():
                                w.destroy()
                            acc = accounts_store.get_account(sid) or {}
                            default_id = acc.get("device_id") or username
                            lbl(dev_wrap, lang.t("device_name_field"), size=8).pack(
                                anchor="w", pady=(0, 3))
                            e = fld(dev_wrap, default_id)
                            e.pack(fill="x", ipady=8)
                            dev_e["widget"] = e
                            dev_wrap.pack(fill="x", pady=(8, 0))

                        role_btns = {}

                        def refresh_role_btns():
                            chosen = selected["role"] or current_role
                            for r, (w, color) in role_btns.items():
                                on = (r == chosen)
                                w.config(bg=color if on else th.CARD,
                                         fg="white" if on else color,
                                         highlightbackground=color if on else th.BORDER,
                                         highlightcolor=color)
                                _ph = icons.photo(w._ph_name, 16, "#ffffff" if on else color, "bold")
                                if _ph is not None:
                                    w.config(image=_ph)
                                    w.image = _ph

                        def show_for(role):
                            selected["role"] = role
                            refresh_role_btns()
                            warn_lbl.config(text="")
                            warn_lbl.pack_forget()
                            dev_wrap.pack_forget()
                            err_lbl.pack_forget()
                            for w in remove_holder.winfo_children():
                                w.destroy()

                            if role != "child":
                                return

                            if (windows_accounts.is_user_admin(username)
                                    and not admin_ack["value"]):
                                warn_lbl.config(text=lang.t("child_cannot_be_admin"))
                                warn_lbl.pack(fill="x", pady=(4, 0))
                                ack_var = tk.BooleanVar(value=False)

                                def on_ack():
                                    if ack_var.get():
                                        admin_ack["value"] = True
                                        show_for("child")

                                cb = tk.Checkbutton(remove_holder,
                                    text=lang.t("child_is_admin_ack"),
                                    variable=ack_var, command=on_ack,
                                    bg=th.BG, fg=th.TEXT, selectcolor=th.CARD,
                                    activebackground=th.BG,
                                    activeforeground=th.TEXT,
                                    font=("Segoe UI", 8), anchor="w",
                                    wraplength=280, justify="left")
                                cb.pack(fill="x", pady=(8, 0))
                                return

                            build_device_field()
                            err_lbl.pack(pady=(6, 0))

                        # Trzy opcje jedna pod drugą, na całą szerokość okna -
                        # w jednym rzędzie ostatnia („Pominięty”) była ucięta.
                        # Wybrana opcja jest wypełniona kolorem, reszta ma
                        # tylko obramowanie. Rola „pominięty” = konto, którego
                        # program w ogóle nie dotyczy (nie liczy czasu, nie
                        # blokuje, nic nie wysyła ani nie odbiera z bazy -
                        # patrz timer_engine._counts_time i
                        # appwrite_client._ensure_realtime).
                        btn_col = tk.Frame(body, bg=th.BG)
                        btn_col.pack(fill="x")

                        def role_option(role, text, color, icon="user"):
                            w = icons.text_label(btn_col, icon, text, size=16, fg=color,
                                         weight="bold", bg=th.CARD,
                                         font=("Segoe UI", 10, "bold"), cursor="hand2",
                                         anchor="center", pady=9,
                                         highlightthickness=1,
                                         highlightbackground=th.BORDER,
                                         highlightcolor=color)
                            w._ph_name = icon
                            w.pack(fill="x", pady=(0, 6))
                            w.bind("<Button-1>", lambda e, r=role: show_for(r))
                            role_btns[role] = (w, color)

                        role_option("parent", lang.t("role_parent"), th.ACCENT, "users-three")
                        role_option("child", lang.t("role_child"), th.GREEN, "baby")
                        role_option("skipped", lang.t("role_skipped"), th.MUTED, "skip-forward")
                        refresh_role_btns()

                        remove_holder.pack(fill="x")
                        tk.Frame(body, bg=th.BG, height=14).pack()

                        def do_save():
                            role = selected["role"]
                            if role is None or role == current_role:
                                p.destroy()
                                return

                            device_id = None
                            if role == "child":
                                if (windows_accounts.is_user_admin(username)
                                        and not admin_ack["value"]):
                                    err_lbl.config(text=lang.t("child_cannot_be_admin"))
                                    return
                                w = dev_e["widget"]
                                did = w.get().strip() if w else ""
                                if not did:
                                    err_lbl.config(text=lang.t("err_device_empty")); return
                                if " " in did:
                                    err_lbl.config(text=lang.t("err_device_space")); return
                                if accounts_store.device_id_taken(did, exclude_sid=sid):
                                    err_lbl.config(text=lang.t("err_device_taken_local")); return
                                device_id = did

                            # NAPRAWA: dziecko -> rodzic zdejmowało blokadę lokalnie,
                            # ale wiersz w Appwrite (z rolą "child" i odliczającym
                            # czasem) zostawał na zawsze - stąd dalsze powiadomienia
                            # o 15/2 minutach mimo że konto nie powinno już w ogóle
                            # figurować jako dziecko. Kasujemy STARY device_id, zanim
                            # accounts_store.set_account go nadpisze poniżej.
                            old_acc = accounts_store.get_account(sid) or {}
                            old_device_id = old_acc.get("device_id")
                            # NAPRAWA: to samo dotyczy przejścia dziecko ->
                            # "pominięty", nie tylko dziecko -> rodzic -
                            # dowolna rola inna niż "child" nie powinna
                            # zostawiać po sobie odliczającego wiersza w bazie.
                            if current_role == "child" and role != "child" and old_device_id:
                                try:
                                    appwrite_client.delete_device(old_device_id)
                                except Exception:
                                    pass

                            accounts_store.set_account(
                                sid, role, username=username,
                                device_id=device_id,
                                display_name=self.config.get_display_name(),
                            )
                            self.config.set_role(role)

                            # NAPRAWA: rodzic -> dziecko czekał do 60s na
                            # okresową sync_all_local_children() w tle, zanim
                            # nowe dziecko w ogóle pojawiało się w Appwrite
                            # (a więc i w Panelu Rodzica na telefonie). Wysyłamy
                            # jego stan od razu, zamiast czekać na pętlę sync.
                            if role == "child" and device_id:
                                try:
                                    appwrite_client._init_commands(device_id)
                                    appwrite_client.push_state(self.config)
                                except Exception:
                                    pass

                            current_lbl.config(text=role_label())
                            p.destroy()
                            if messagebox.askyesno(lang.t("ok"),
                                                   lang.t("role_change_restart_notice"),
                                                   parent=win):
                                win.destroy()
                                restart_app()

                        save_btn = btn(body, lang.t("confirm"), do_save, th.ACCENT)
                        save_btn.pack(fill="x", ipady=8)

                    _popup(lang.t("popup_change_role"), 360, 520, build)

                btn(right, lang.t("btn_change"), open_role_popup, th.ACCENT, outline=True).pack(
                    ipadx=10, ipady=4)

            settings_row("language", lang.t("row_change_lang"), build_lang_row)
            settings_row("lock", lang.t("row_change_pin"), build_pin_row)
            if not self.config.is_parent():
                settings_row("device", lang.t("row_change_device"), build_device_row)
            settings_row("family", lang.t("row_change_role"), build_role_row, last=True)

            if not self.config.is_skipped():
                # WYDAJNOSC: pozostale sekcje NIE sa budowane od razu - kazda
                # z nich to kilkadziesiat widgetow (Canvas+Scrollbar+Frame per
                # dziecko/urzadzenie/licencja), co przy otwieraniu Panelu
                # Rodzica powodowalo odczuwalne zamulenie okna na kilka
                # sekund. Teraz buduje sie dopiero po pierwszym kliknieciu
                # w menu (switch_section -> section_builders[key]()).
                def _make_children():
                    outer, p = make_scroll_pad(content)
                    self._build_children_section(p, card, btn, fld, lbl, _popup,
                                                 enable_when_filled, win)
                    return outer
                section_builders["children"] = _make_children

                def _make_facts():
                    outer, p = make_scroll_pad(content)
                    self._build_fun_facts_section(p, card, btn, fld, lbl, _popup,
                                                  enable_when_filled, win)
                    return outer
                section_builders["facts"] = _make_facts

                def _make_devices():
                    outer, p = make_scroll_pad(content)
                    self._build_devices_section(p, card, btn, lbl, _popup, win)
                    return outer
                section_builders["devices"] = _make_devices

                def _make_licenses():
                    outer, p = make_scroll_pad(content)
                    self._build_licenses_section(p, card, btn)
                    return outer
                section_builders["licenses"] = _make_licenses

            def _show_security_notice(risky):
                if not win.winfo_exists():
                    return

                def build(p, body):
                    tk.Label(body, text=lang.t("security_notice_body"),
                             bg=th.CARD, fg=th.TEXT, font=("Segoe UI", 9),
                             wraplength=340, justify="left").pack(
                                 anchor="w", pady=(0, 10))

                    def remove(username):
                        ok, msg = windows_accounts.remove_admin_rights(username)
                        if ok:
                            messagebox.showinfo(
                                lang.t("ok"),
                                lang.t("security_notice_fixed", u=username),
                                parent=p)
                            p.destroy()
                            try:
                                win.after(250, _check_security)
                            except Exception:
                                pass
                        else:
                            messagebox.showerror(lang.t("error"), msg, parent=p)

                    for username in risky:
                        btn(body, f"{lang.t('btn_remove_admin')} - {username}",
                            lambda u=username: remove(u), th.RED).pack(
                                fill="x", ipady=8, pady=(0, 6))

                _popup(lang.t("security_notice_title"), 430,
                       220 + 46 * len(risky), build)

            def _check_security():
                """Pop-up z wymaganymi zmianami bezpieczeństwa: konto dziecka
                z uprawnieniami administratora może wyłączyć kontrolę."""
                if not self.config.is_parent():
                    return

                def _work():
                    risky = []
                    try:
                        admins = {}
                        for user in windows_accounts.list_local_users():
                            name = (user.get("username") or "").strip().lower()
                            if name:
                                admins[name] = bool(user.get("is_admin"))
                        seen = set()
                        for acc in accounts_store.list_children():
                            username = (acc.get("username") or "").strip()
                            key = username.lower()
                            if not username or key in seen:
                                continue
                            seen.add(key)
                            if admins.get(key):
                                risky.append(username)
                    except Exception:
                        return
                    if not risky:
                        return
                    try:
                        tk_manager.schedule(
                            lambda: _show_security_notice(risky))
                    except Exception:
                        pass

                threading.Thread(target=_work, daemon=True,
                                 name="SecurityCheck").start()

            win.after(700, _check_security)

            for _key, _nav_lbl in nav_labels.items():
                _nav_lbl.bind("<Button-1>", lambda e, k=_key: switch_section(k))

            switch_section("panel")

            def refresh_loop():
                try:
                    refresh_remaining()
                    win.after(1000, refresh_loop)
                except Exception:
                    pass
            win.after(1000, refresh_loop)

        pe.focus_set()

    def _build_children_section(self, pad, card, btn, fld, lbl, _popup,
                                 enable_when_filled, win):
        """Sekcja Panelu Rodzica: ustawienia WSZYSTKICH dzieci -
        skonfigurowanych lokalnie na tym komputerze oraz widocznych
        w Appwrite (mogą pochodzić z innych komputerów)."""
        th = Theme()

        anchor = tk.Frame(pad, bg=th.BG, height=1)
        anchor.pack(fill="x")
        self._last_section_anchor = anchor

        tk.Frame(pad, bg=th.BG, height=28).pack()
        tk.Frame(pad, bg=th.SEP, height=1).pack(fill="x")
        tk.Frame(pad, bg=th.BG, height=18).pack()

        tk.Label(pad, text=lang.t("children_title"), bg=th.BG, fg=th.TEXT,
                 font=("Segoe UI", 19, "bold"), anchor="w").pack(fill="x")
        tk.Label(pad, text=lang.t("children_subtitle"), bg=th.BG, fg=th.MUTED,
                 font=("Segoe UI", 10), anchor="w").pack(fill="x", pady=(2, 16))

        container = tk.Frame(pad, bg=th.BG)
        container.pack(fill="x")

        # --- Kafelki dzieci: pod listą kafelek „+” (dodaj dziecko) ---------
        # Ten sam `card()` co przy dzieciach, więc kafelek ma identyczny
        # rozmiar i zaokrąglone rogi jak kafelki powyżej.
        add_wrap = tk.Frame(pad, bg=th.BG)
        add_wrap.pack(fill="x")

        def _open_new_child():
            if not appwrite_client.is_configured():
                messagebox.showerror(lang.t("error"), lang.t("children_no_appwrite"),
                                     parent=win)
                return

            def build(p, body):
                lbl(body, lang.t("children_name"), size=9).pack(anchor="w", pady=(0, 4))
                e = fld(body, "")
                e.pack(fill="x", ipady=8)
                tk.Frame(body, bg=th.BG, height=10).pack()

                def save():
                    name = e.get().strip()
                    if not name:
                        return
                    child_id = appwrite_client.create_child(name)
                    p.destroy()
                    if not child_id:
                        msg = (lang.t("children_no_appwrite")
                               if not appwrite_client.is_configured()
                               else lang.t("children_need_schema"))
                        messagebox.showerror(lang.t("error"), msg, parent=win)
                        return
                    win.after(200, render)

                sb = btn(body, lang.t("children_add_tile"), save, th.ACCENT, enabled=False)
                sb.pack(fill="x", ipady=8)
                enable_when_filled([e], sb)
                e.focus_set()

            _popup(lang.t("children_new_child"), 340, 200, build)

        def _open_convert():
            ok, children = appwrite_client.list_children()
            if not ok or not children:
                return
            items = sorted(children.items(),
                           key=lambda kv: (kv[1].get("display_name") or kv[0]).lower())

            def build(p, body):
                lbl(body, lang.t("children_convert_hint"), size=8).pack(
                    anchor="w", pady=(0, 8))
                vars_ = []
                for cid, data in items:
                    devices = data.get("devices") or []
                    label = data.get("display_name") or cid
                    if len(devices) > 1:
                        label += f"  ({len(devices)})"
                    var = tk.BooleanVar(value=False)
                    cb = tk.Checkbutton(body, text=label, variable=var, anchor="w",
                                        bg=th.BG, fg=th.TEXT, activebackground=th.BG,
                                        activeforeground=th.TEXT, selectcolor=th.BG2,
                                        font=("Segoe UI", 9), cursor="hand2")
                    cb.pack(fill="x", pady=2)
                    vars_.append((cid, var))

                lbl(body, lang.t("children_name"), size=9).pack(anchor="w", pady=(10, 4))
                name_e = fld(body, "")
                name_e.pack(fill="x", ipady=6)

                def save():
                    chosen = [cid for cid, v in vars_ if v.get()]
                    if len(chosen) < 2:
                        messagebox.showerror(lang.t("error"),
                                             lang.t("children_convert_err"), parent=p)
                        return
                    merged = appwrite_client.merge_children(
                        chosen, name=name_e.get().strip())
                    p.destroy()
                    if merged:
                        win.after(200, render)
                    else:
                        messagebox.showerror(lang.t("error"),
                                             lang.t("children_need_schema"), parent=win)

                sb = btn(body, lang.t("children_convert_ok"), save, th.ACCENT, enabled=False)
                sb.pack(fill="x", pady=(10, 0), ipady=8)
                enable_when_filled([name_e], sb)

            _popup(lang.t("children_convert"), 440, 470, build)

        def _build_add_tile():
            add_card = card(add_wrap)
            add_card.pack(fill="x", pady=(6, 0))
            plus = tk.Label(add_card, text="+", bg=th.CARD, fg=th.ACCENT,
                            font=("Segoe UI", 24, "bold"), cursor="hand2")
            plus.pack(pady=(0, 0))
            add_lbl = tk.Label(add_card, text=lang.t("children_add_tile"), bg=th.CARD,
                               fg=th.MUTED, font=("Segoe UI", 10), cursor="hand2")
            add_lbl.pack(pady=(0, 6))
            for w in (add_card, plus, add_lbl):
                w.bind("<Button-1>", lambda e: _open_new_child())

            conv = tk.Label(add_wrap, text=lang.t("children_convert"), bg=th.BG,
                            fg=th.ACCENT, font=("Segoe UI", 9, "underline"),
                            cursor="hand2")
            conv.pack(anchor="e", pady=(8, 0))
            conv.bind("<Button-1>", lambda e: _open_convert())

        _build_add_tile()

        # Stara baza Appwrite (bez kolumn child_id/devices) - jasna naprawa
        # przez ten sam kreator: dodaje TYLKO brakujące kolumny.
        def _build_schema_notice():
            try:
                ok = appwrite_client.has_child_columns()
            except Exception:
                ok = True
            if ok:
                return

            def fix():
                import appwrite_wizard

                def on_finish(res, wiz):
                    try:
                        appwrite_wizard.commit_config(res)
                    except Exception:
                        return
                    wiz.win.destroy()
                    restart_app()

                appwrite_wizard.open_window(win, th, on_finish)

            box = card(add_wrap)
            box.pack(fill="x", pady=(8, 0))
            tk.Label(box, text=lang.t("children_schema_missing"), bg=th.CARD, fg=th.RED,
                     font=("Segoe UI", 9), anchor="w", wraplength=560,
                     justify="left").pack(fill="x")
            fb = btn(box, lang.t("children_schema_fix"), fix, th.ACCENT, outline=True)
            fb.pack(anchor="w", pady=(8, 0))

        _build_schema_notice()

        expanded_ids = set()

        expanded_ids = set()
        _auto_sync = {"running": False}

        def gather_children():
            local = {c["device_id"]: c for c in accounts_store.list_children() if c.get("device_id")}
            remote = {}
            locked = {}
            pending = {}
            fb_ok = appwrite_client.is_configured()
            if fb_ok:
                ok, children_data = appwrite_client.list_children()
                if ok:
                    for dev_id, dev in (children_data or {}).items():
                        state = (dev or {}).get("state") or {}
                        if state.get("role") == "parent":
                            continue
                        remote[dev_id] = state
                        cmds = (dev or {}).get("commands") or {}
                        locked[dev_id] = bool(cmds.get("device_locked"))
                        try:
                            pending[dev_id] = (
                                max(0, int(cmds.get("add_minutes") or 0))
                                - max(0, int(cmds.get("remove_minutes") or 0))
                            )
                        except (TypeError, ValueError):
                            pending[dev_id] = 0
            all_ids = sorted(set(local.keys()) | set(remote.keys()))
            return all_ids, local, remote, fb_ok, locked, pending

        skeleton = {"bars": [], "first_done": False}

        def _show_skeleton():
            """Skeleton loading: zaokrąglone karty-zastępniki na czas
            pobierania listy dzieci z Appwrite (zamiast pustej sekcji)."""
            for w in container.winfo_children():
                w.destroy()
            skeleton["bars"] = []
            for _ in range(3):
                row = card(container)
                row.pack(fill="x", pady=6)
                head = tk.Frame(row, bg=th.CARD)
                head.pack(fill="x")
                name_bar = _SkeletonBar(head, th.CARD, th.BG2, height=14,
                                        radius=7, width=180)
                name_bar.pack(side="left")
                skeleton["bars"].append(name_bar)
                sub_bar = _SkeletonBar(row, th.CARD, th.BG2, height=10,
                                       radius=5, width=110)
                sub_bar.pack(anchor="w", pady=(12, 0))
                skeleton["bars"].append(sub_bar)

        def _paint(all_ids, local, remote, fb_ok, locked, pending=None):
            pending = pending or {}
            skeleton["bars"] = []
            for w in container.winfo_children():
                w.destroy()

            # Dziecko skonfigurowane lokalnie (np. w kreatorze początkowym),
            # którego jeszcze nie ma w bazie: dodajemy je teraz w tle i
            # odświeżamy listę, zamiast zostawiać komunikat „brak danych z
            # Appwrite” do następnej synchronizacji. Tylko raz na otwarcie
            # sekcji + ręczne „Odśwież” ponawia próbę.
            missing = [d for d in local if d not in remote]
            if fb_ok and missing and not _auto_sync["running"]:
                _auto_sync["running"] = True

                def _bg_sync():
                    try:
                        appwrite_client.sync_all_local_children()
                    except Exception:
                        pass
                    finally:
                        _auto_sync["running"] = False
                        try:
                            win.after(0, _schedule_render)
                        except Exception:
                            pass
                threading.Thread(target=_bg_sync, daemon=True).start()

            if not fb_ok:
                branding.make_icon_label(container, "warning", lang.t("children_no_appwrite"),
                         bg=th.BG, fg=th.MUTED, font=("Segoe UI", 9),
                         wraplength=640, justify="left", anchor="w").pack(
                             fill="x", pady=(0, 12))

            if not all_ids:
                tk.Label(container, text=lang.t("children_empty"),
                         bg=th.BG, fg=th.MUTED, font=("Segoe UI", 9),
                         wraplength=640, justify="left", anchor="w").pack(
                             fill="x", pady=(0, 10))
                return

            for dev_id in all_ids:
                state = remote.get(dev_id, {})
                loc = local.get(dev_id, {})
                name = state.get("display_name") or loc.get("display_name") or dev_id
                is_expanded = dev_id in expanded_ids

                row = card(container)
                row.pack(fill="x", pady=6)

                # WYMAGANIE: nazwa (pseudonim) dziecka jest widoczna od razu,
                # ale JEGO CZAS (i przyciski zarządzania nim) pokazują się
                # dopiero po kliknięciu / rozwinięciu tego konkretnego
                # dziecka - żaden "wspólny" czas nie jest tu nigdy widoczny
                # od razu.
                head = tk.Frame(row, bg=th.CARD, cursor="hand2")
                head.pack(fill="x")
                name_lbl = branding.make_icon_label(head, "children", name, bg=th.CARD, fg=th.TEXT,
                         font=("Segoe UI", 12, "bold"), cursor="hand2")
                name_lbl.pack(side="left")
                chevron_lbl = branding.get_icon_widget(head, "chevron_up" if is_expanded else "chevron_down",
                         th.CARD, size=14, fg=th.MUTED)
                chevron_lbl.configure(cursor="hand2")
                chevron_lbl.pack(side="right")
                id_lbl = tk.Label(head, text=dev_id, bg=th.CARD, fg=th.MUTED,
                         font=("Segoe UI", 8), cursor="hand2")
                id_lbl.pack(side="right", padx=(0, 10))

                def toggle(d=dev_id):
                    if d in expanded_ids:
                        expanded_ids.discard(d)
                    else:
                        expanded_ids.add(d)
                    render()

                for w in (head, name_lbl, chevron_lbl, id_lbl):
                    w.bind("<Button-1>", lambda e, d=dev_id: toggle(d))

                if not is_expanded:
                    continue

                details = tk.Frame(row, bg=th.CARD)
                details.pack(fill="x")

                if state:
                    # Zaległe polecenia +/- (jeszcze nie zastosowane przez
                    # dziecko) doliczamy od razu, żeby karta nie pokazywała
                    # starej wartości po kliknięciu.
                    rem = max(0, state.get("remaining_minutes", 0) + pending.get(dev_id, 0))
                    lim = state.get("daily_limit_minutes", 0)
                    tk.Label(details, text=f"{lang.t('stat_remaining')}: {_fmt_hm(rem)}    "
                                        f"{lang.t('card_limit_title')}: {_fmt_hm(lim)}",
                             bg=th.CARD, fg=th.MUTED, font=("Segoe UI", 9),
                             anchor="w").pack(fill="x", pady=(6, 10))

                    devs = state.get("devices") or []

                    btn_row = tk.Frame(details, bg=th.CARD)
                    btn_row.pack(fill="x")
                    btn_row.columnconfigure((0, 1, 2, 3), weight=1)

                    def open_add(d=dev_id):
                        def build(p, body):
                            lbl(body, lang.t("add_min_label"), size=9).pack(anchor="w", pady=(0, 4))
                            e = fld(body, "30")
                            e.pack(fill="x", ipady=8)
                            tk.Frame(body, bg=th.BG, height=10).pack()

                            def save():
                                try:
                                    n = int(e.get())
                                    if n <= 0: raise ValueError()
                                except Exception:
                                    return
                                appwrite_client.send_command_to_child(d, {"add_minutes": n})
                                p.destroy()
                                win.after(400, render)

                            sb = btn(body, lang.t("child_add_time"), save, th.GREEN, enabled=False)
                            sb.pack(fill="x", ipady=8)
                            enable_when_filled([e], sb)
                            e.focus_set()

                        _popup(lang.t("child_add_time"), 300, 190, build)

                    def open_remove(d=dev_id):
                        def build(p, body):
                            lbl(body, lang.t("remove_min_label"), size=9).pack(anchor="w", pady=(0, 4))
                            e = fld(body, "30")
                            e.pack(fill="x", ipady=8)
                            tk.Frame(body, bg=th.BG, height=10).pack()

                            def save():
                                try:
                                    n = int(e.get())
                                    if n <= 0: raise ValueError()
                                except Exception:
                                    return
                                appwrite_client.send_command_to_child(d, {"remove_minutes": n})
                                p.destroy()
                                win.after(400, render)

                            sb = btn(body, lang.t("child_remove_time"), save, th.RED, enabled=False)
                            sb.pack(fill="x", ipady=8)
                            enable_when_filled([e], sb)
                            e.focus_set()

                        _popup(lang.t("child_remove_time"), 300, 190, build)

                    def open_limit(d=dev_id, current=lim, weekly_current=(state.get("weekly_limits") or {})):
                        def build(p, body):
                            lbl(body, lang.t("weekly_limits_desc"), size=8).pack(
                                anchor="w", pady=(0, 10))

                            # Uzupełnij dni, których jeszcze nie ma w Appwrite
                            # (np. dziecko z wersji sprzed limitów tygodniowych)
                            # aktualnym limitem dziennym, żeby pola nie były puste.
                            merged_weekly = {
                                day: weekly_current.get(day, current)
                                for day in config_manager.WEEKDAY_KEYS
                            }
                            entries = self._weekly_limit_rows(body, merged_weekly, fld, th)

                            tk.Frame(body, bg=th.BG, height=10).pack()

                            def save():
                                new_vals = {}
                                try:
                                    for day_key, e in entries.items():
                                        n = int(e.get())
                                        if n < 0:
                                            raise ValueError()
                                        new_vals[day_key] = n
                                except Exception:
                                    return
                                # Wysyłamy zdalną komendę do dziecka - zapisze
                                # się ona w bazie Appwrite, dziecko odbierze
                                # ją przy najbliższym sprawdzeniu komend (do 5s)
                                # i zastosuje lokalnie w swoim pliku konfiguracji.
                                appwrite_client.send_command_to_child(d, {"weekly_limits": new_vals})
                                p.destroy()
                                win.after(400, render)

                            sb = btn(body, lang.t("child_set_limit"), save, th.ACCENT, enabled=False)
                            sb.pack(fill="x", ipady=8)
                            enable_when_filled(list(entries.values()), sb)

                        _popup(lang.t("popup_weekly_limits"), 340, 470, build)

                    def toggle_lock(d=dev_id, currently_locked=locked.get(dev_id, False)):
                        appwrite_client.send_command_to_child(
                            d, {"device_locked": not currently_locked})
                        win.after(400, render)

                    is_locked = locked.get(dev_id, False)
                    lock_label = lang.t("child_unlock") if is_locked else lang.t("child_lock")
                    lock_color = th.GREEN if is_locked else "#dc2626"

                    btn(btn_row, lang.t("child_add_time"), open_add, th.GREEN,
                        outline=True, pady=5).grid(row=0, column=0, sticky="ew", padx=(0, 4))
                    btn(btn_row, lang.t("child_remove_time"), open_remove, th.RED,
                        outline=True, pady=5).grid(row=0, column=1, sticky="ew", padx=4)
                    btn(btn_row, lang.t("child_set_limit"), open_limit, th.ACCENT,
                        outline=True, pady=5).grid(row=0, column=2, sticky="ew", padx=4)
                    btn(btn_row, lock_label, toggle_lock, lock_color,
                        outline=True, pady=5, icon_key="lock").grid(row=0, column=3, sticky="ew", padx=(4, 0))
                else:
                    tk.Label(details, text=lang.t("children_local_only"),
                             bg=th.CARD, fg=th.MUTED, font=("Segoe UI", 8),
                             anchor="w").pack(fill="x", pady=(4, 8))

                # Zmiana nazwy dziecka:
                # - "nazwa techniczna" (device_id, klucz rekordu w Appwrite)
                #   jest zmienialna TYLKO dla dzieci skonfigurowanych LOKALNIE
                #   na tym komputerze (mamy ich SID, więc możemy
                #   zaktualizować accounts_store), z pełną migracją danych
                #   w Appwrite (patrz appwrite_client.rename_child);
                # - "nazwa wyświetlana" (display_name, tylko kosmetyczna,
                #   pokazywana w Panelu i aplikacji mobilnej) jest zmienialna
                #   dla KAŻDEGO dziecka widocznego w Appwrite, także tego
                #   skonfigurowanego na innym komputerze (patrz
                #   appwrite_client.set_display_name).
                name_btn_row = tk.Frame(row, bg=th.CARD)
                name_btn_row.pack(fill="x", pady=(0, 8))

                def open_display_name(d=dev_id, sid=loc.get("sid"), loc=loc, current=name):
                    def build(p, body):
                        lbl(body, lang.t("display_name_label"), size=9).pack(
                            anchor="w", pady=(0, 4))
                        e = fld(body, current)
                        e.pack(fill="x", ipady=8)
                        err_l = tk.Label(body, text="", bg=th.BG, fg=th.RED,
                                         font=("Segoe UI", 8), wraplength=280,
                                         justify="left", anchor="w")
                        err_l.pack(fill="x", pady=(6, 0))
                        tk.Frame(body, bg=th.BG, height=6).pack()

                        def save():
                            new_name = e.get().strip()
                            if not new_name:
                                err_l.config(text=lang.t("err_positive")); return
                            ok = appwrite_client.set_display_name(d, new_name)
                            if sid:
                                accounts_store.set_account(
                                    sid, loc.get("role", "child"),
                                    username=loc.get("username", ""),
                                    device_id=d,
                                    display_name=new_name,
                                )
                            elif not ok:
                                err_l.config(text=lang.t("err_rename_failed")); return
                            p.destroy()
                            win.after(300, render)

                        sb = btn(body, lang.t("btn_change_display_name"), save,
                                th.PURPLE, enabled=False)
                        sb.pack(fill="x", ipady=8)
                        enable_when_filled([e], sb)
                        e.focus_set()

                    _popup(lang.t("display_name_title"), 320, 220, build)

                btn(name_btn_row, lang.t("btn_change_display_name"), open_display_name,
                    th.PURPLE, outline=True, pady=4, icon_key="rename").pack(
                        side="left", ipadx=8)

                if loc.get("sid"):
                    def open_rename(d=dev_id, sid=loc.get("sid"), loc=loc):
                        def build(p, body):
                            lbl(body, lang.t("rename_child_label"), size=9).pack(
                                anchor="w", pady=(0, 4))
                            e = fld(body, d)
                            e.pack(fill="x", ipady=8)
                            err_l = tk.Label(body, text="", bg=th.BG, fg=th.RED,
                                             font=("Segoe UI", 8), wraplength=280,
                                             justify="left", anchor="w")
                            err_l.pack(fill="x", pady=(6, 0))
                            tk.Frame(body, bg=th.BG, height=6).pack()

                            def save():
                                new_id = e.get().strip()
                                if not new_id or " " in new_id:
                                    err_l.config(text=lang.t("err_positive")); return
                                if new_id == d:
                                    p.destroy(); return
                                if accounts_store.device_id_taken(new_id, exclude_sid=sid):
                                    err_l.config(text=lang.t("err_device_taken_local")); return
                                if appwrite_client.is_configured():
                                    fb_url = appwrite_client._load_config().get("project_url", "")
                                    if fb_url and appwrite_client.check_device_exists(fb_url, new_id):
                                        err_l.config(text=lang.t("err_device_taken_remote")); return
                                if not appwrite_client.rename_child(d, new_id):
                                    err_l.config(text=lang.t("err_rename_failed")); return
                                accounts_store.set_account(
                                    sid, loc.get("role", "child"),
                                    username=loc.get("username", ""),
                                    device_id=new_id,
                                    display_name=loc.get("display_name") or new_id,
                                )
                                if new_id in expanded_ids or d in expanded_ids:
                                    expanded_ids.discard(d)
                                    expanded_ids.add(new_id)
                                appwrite_client._config = None
                                p.destroy()
                                win.after(300, render)

                            sb = btn(body, lang.t("btn_rename"), save, th.ACCENT, enabled=False)
                            sb.pack(fill="x", ipady=8)
                            enable_when_filled([e], sb)
                            e.focus_set()

                        _popup(lang.t("rename_child_title"), 320, 220, build)

                    btn(name_btn_row, lang.t("btn_rename"), open_rename, th.ACCENT,
                        outline=True, pady=4, icon_key="rename").pack(
                            side="left", ipadx=8, padx=(8, 0))

                # Usunięcie dziecka: kasuje jego wiersz w bazie (limit, stan,
                # komendy) i odłącza konta Windows przypisane do tego dziecka
                # (rola „pominięty”), żeby auto-sync nie odtworzył wpisu przy
                # następnym odświeżeniu.
                state_devs = state.get("devices") or []

                def open_delete(d=dev_id, name=name, state_devs=state_devs):
                    def build(p, body):
                        tk.Label(body,
                                 text=lang.t("delete_child_confirm", name=name),
                                 bg=th.CARD, fg=th.TEXT, font=("Segoe UI", 9),
                                 wraplength=320, justify="left").pack(
                                     anchor="w", pady=(0, 10))
                        err_l = tk.Label(body, text="", bg=th.CARD, fg=th.RED,
                                         font=("Segoe UI", 8), wraplength=320,
                                         justify="left", anchor="w")

                        def do_delete():
                            if (appwrite_client.is_configured()
                                    and not appwrite_client.delete_device(d)):
                                err_l.config(text=lang.t("delete_child_failed"))
                                err_l.pack(fill="x", pady=(6, 0))
                                return
                            wanted = {d}
                            for dev in state_devs:
                                did = str((dev or {}).get("device_id") or "")
                                if did:
                                    wanted.add(did)
                            for acc in accounts_store.list_children():
                                if (acc.get("child_id") == d or
                                        acc.get("device_id") in wanted):
                                    try:
                                        accounts_store.set_account(
                                            acc.get("sid"), "skipped",
                                            username=acc.get("username", ""),
                                            device_id="", child_id="")
                                    except Exception:
                                        pass
                            expanded_ids.discard(d)
                            p.destroy()
                            win.after(300, render)

                        del_btn = btn(body, lang.t("btn_delete_child"),
                                      do_delete, th.RED)
                        del_btn.pack(fill="x", ipady=8)

                    _popup(lang.t("delete_child_title"), 360, 220, build)

                btn(name_btn_row, lang.t("btn_delete_child"), open_delete, th.RED,
                    outline=True, pady=4, icon_key="remove").pack(
                        side="left", ipadx=8, padx=(8, 0))

        def render(initial=False):
            for w in container.winfo_children():
                w.destroy()

            if initial and not skeleton["first_done"]:
                # Pierwsze wejście w „Dzieci”: pokaż skeleton i pobierz dane
                # w tle, żeby okno nie zamarzło na czas zapytania do Appwrite.
                _show_skeleton()

                def _work():
                    try:
                        data = gather_children()
                    except Exception:
                        data = ([], {}, {}, False, {}, {})

                    def _done():
                        if not win.winfo_exists():
                            return
                        skeleton["first_done"] = True
                        _paint(*data)

                    try:
                        win.after(0, _done)
                    except Exception:
                        pass

                threading.Thread(target=_work, daemon=True).start()
                return

            skeleton["first_done"] = True
            _paint(*gather_children())

        render(initial=True)

        # --- Realtime: lista dzieci odświeża się sama, gdy zmieni się stan
        # dziecka (pozostały czas, limit, nazwa, blokada) - bez klikania
        # „Odśwież”. Odświeżamy tylko, gdy zmieniło się coś, co widać na
        # karcie, i z krótkim opóźnieniem (kilka zdarzeń naraz = jedno
        # przerysowanie).
        _sig_cache = {}
        _render_job = {"id": None}

        def _child_sig(rec):
            cmds = rec.get("commands") or {}
            try:
                remaining = round(float(rec.get("remaining_minutes") or 0))
            except Exception:
                remaining = 0
            return (rec.get("display_name"), rec.get("daily_limit_minutes"),
                    remaining, bool(cmds.get("device_locked")))

        def _render_now():
            _render_job["id"] = None
            try:
                if win.winfo_exists():
                    render()
            except Exception:
                pass

        def _schedule_render():
            try:
                if win.winfo_exists() and _render_job["id"] is None:
                    _render_job["id"] = win.after(300, _render_now)
            except Exception:
                pass

        def _on_child_change(device_id, rec, typ):
            # Wołane z wątku Realtime - do Tk wracamy przez win.after.
            try:
                sig = None if typ == "DELETE" else _child_sig(rec)
                if _sig_cache.get(device_id, "?") == sig:
                    return
                _sig_cache[device_id] = sig
                win.after(0, _schedule_render)
            except Exception:
                pass

        appwrite_client.add_children_listener(_on_child_change)

        def _stop_live_refresh(event=None):
            if event is not None and event.widget is not win:
                return
            appwrite_client.remove_children_listener(_on_child_change)

        try:
            win.bind("<Destroy>", _stop_live_refresh, add="+")
        except Exception:
            pass

        refresh_row = tk.Frame(pad, bg=th.BG)
        refresh_row.pack(fill="x", pady=(4, 0))
        btn(refresh_row, lang.t("child_refresh"), render, th.ACCENT,
            outline=True, pady=5, icon_key="refresh").pack(ipadx=10)

    def _build_fun_facts_section(self, pad, card, btn, fld, lbl, _popup,
                                  enable_when_filled, win):
        """Sekcja Panelu Rodzica (tylko konto rodzica): „Ciekawostki” -
        pula tekstów pokazywanych dziecku na ekranie blokady zamiast samego
        zakazu (klik w logo na ekranie blokady losuje jedną z nich). Patrz
        fun_facts.py oraz appwrite_client._process_new_facts (import z
        aplikacji mobilnej przez kolejkę /new_facts)."""
        th = Theme()
        import fun_facts

        anchor = tk.Frame(pad, bg=th.BG, height=1)
        anchor.pack(fill="x")
        self._last_section_anchor = anchor

        tk.Frame(pad, bg=th.BG, height=28).pack()
        tk.Frame(pad, bg=th.SEP, height=1).pack(fill="x")
        tk.Frame(pad, bg=th.BG, height=18).pack()

        tk.Label(pad, text=lang.t("facts_title"), bg=th.BG, fg=th.TEXT,
                 font=("Segoe UI", 19, "bold"), anchor="w").pack(fill="x")
        tk.Label(pad, text=lang.t("facts_subtitle"), bg=th.BG, fg=th.MUTED,
                 font=("Segoe UI", 10), anchor="w", wraplength=640,
                 justify="left").pack(fill="x", pady=(2, 16))

        toggles_card = card(pad, padx=0, pady=0)
        toggles_card.pack(fill="x")

        def toggle_row(label_key, getter, setter, last=False):
            row = tk.Frame(toggles_card, bg=th.CARD, padx=18, pady=14)
            row.pack(fill="x")
            tk.Label(row, text=lang.t(label_key), bg=th.CARD, fg=th.TEXT,
                    font=("Segoe UI", 10, "bold")).pack(side="left")

            state_lbl = tk.Label(row, text="", bg=th.CARD,
                                 font=("Segoe UI", 9, "bold"), cursor="hand2",
                                 padx=12, pady=4)
            state_lbl.pack(side="right")

            def refresh():
                on = getter()
                state_lbl.config(
                    text=(lang.t("toggle_on") if on else lang.t("toggle_off")),
                    bg=(th.GREEN if on else th.DISABLED),
                    fg=("white" if on else th.MUTED),
                )

            def flip(event=None):
                setter(not getter())
                refresh()
                # NAPRAWA: wlacz/wylacz ciekawostek (i "domyslne wlacz/wylacz")
                # czekalo wczesniej do kolejnego cyklu petli synchronizacji
                # (do 60s), zanim telefon w ogole zobaczyl zmiane - teraz
                # wysylane od razu, w tle.
                try:
                    appwrite_client.sync_fun_facts_now()
                except Exception:
                    pass

            state_lbl.bind("<Button-1>", flip)
            refresh()

            if not last:
                tk.Frame(toggles_card, bg=th.SEP, height=1).pack(fill="x", padx=18)

        toggle_row("facts_enable", fun_facts.is_enabled, fun_facts.set_enabled)
        toggle_row("facts_enable_default",
                   lambda: fun_facts.get_settings()["default_enabled"],
                   fun_facts.set_default_facts_enabled, last=True)

        tk.Frame(pad, bg=th.BG, height=22).pack()

        tk.Label(pad, text=lang.t("facts_parent_title"), bg=th.BG, fg=th.TEXT,
                 font=("Segoe UI", 13, "bold"), anchor="w").pack(fill="x", pady=(0, 4))
        tk.Label(pad, text=lang.t("facts_parent_subtitle"), bg=th.BG, fg=th.MUTED,
                 font=("Segoe UI", 9), anchor="w", wraplength=640,
                 justify="left").pack(fill="x", pady=(0, 12))

        facts_list_wrap = tk.Frame(pad, bg=th.BG)
        facts_list_wrap.pack(fill="x")

        def _child_display_name(child_id: str) -> str:
            if not child_id:
                return lang.t("facts_scope_global")
            for c in accounts_store.list_children():
                if c.get("device_id") == child_id:
                    return c.get("display_name") or child_id
            return child_id

        def refresh_facts_list():
            for w in facts_list_wrap.winfo_children():
                w.destroy()
            facts = fun_facts.get_parent_facts()
            if not facts:
                tk.Label(facts_list_wrap, text=lang.t("facts_parent_empty"),
                         bg=th.BG, fg=th.MUTED, font=("Segoe UI", 9),
                         wraplength=640, justify="left", anchor="w").pack(
                             fill="x", pady=(0, 10))
                return
            for entry in facts:
                text = entry["text"]
                child_id = entry["child_id"]
                row = card(facts_list_wrap, padx=14, pady=10)
                row.pack(fill="x", pady=4)

                info = tk.Frame(row, bg=th.CARD)
                info.pack(side="left", fill="x", expand=True)
                tk.Label(info, text=text, bg=th.CARD, fg=th.TEXT,
                         font=("Segoe UI", 9), wraplength=460, justify="left",
                         anchor="w").pack(fill="x", anchor="w")
                scope_key, scope_label = (("language", lang.t("facts_scope_global")) if not child_id
                              else ("children", _child_display_name(child_id)))
                branding.make_icon_label(info, scope_key, scope_label, bg=th.CARD, fg=th.MUTED,
                         font=("Segoe UI", 8), anchor="w").pack(fill="x", anchor="w", pady=(3, 0))

                remove_lbl = branding.get_icon_widget(row, "remove", th.CARD, size=13, font_size=11)
                remove_lbl.configure(fg=th.RED, cursor="hand2", padx=8)
                remove_lbl.pack(side="right")

                def remove(event=None, t=text, c=child_id):
                    fun_facts.remove_parent_fact(t, c)
                    refresh_facts_list()
                    try:
                        appwrite_client.sync_fun_facts_now()
                    except Exception:
                        pass
                remove_lbl.bind("<Button-1>", remove)

        def open_add_fact_popup():
            children_ids = [c["device_id"] for c in accounts_store.list_children() if c.get("device_id")]
            scope_names = [lang.t("facts_scope_global")] + [_child_display_name(c) for c in children_ids]
            scope_ids = [""] + children_ids

            def build(p, body):
                lbl(body, lang.t("facts_scope_label"), size=9).pack(anchor="w", pady=(0, 4))
                scope_cb = ttk.Combobox(body, values=scope_names, state="readonly",
                                         font=("Segoe UI", 9))
                scope_cb.set(scope_names[0])
                scope_cb.pack(fill="x", ipady=4)
                tk.Frame(body, bg=th.BG, height=10).pack()

                lbl(body, lang.t("facts_add_label"), size=9).pack(anchor="w", pady=(0, 4))
                txt = tk.Text(body, height=4, bg=th.INPUT_BG, fg=th.INPUT_FG,
                             insertbackground=th.INPUT_FG, font=("Segoe UI", 10),
                             relief="flat", bd=0, wrap="word",
                             highlightthickness=1, highlightbackground=th.BORDER,
                             highlightcolor=th.ACCENT)
                txt.pack(fill="x", ipady=6)
                tk.Frame(body, bg=th.BG, height=12).pack()

                def save():
                    val = txt.get("1.0", "end").strip()
                    if not val:
                        messagebox.showerror(lang.t("error"), lang.t("err_positive"), parent=p)
                        return
                    chosen_child = scope_ids[scope_names.index(scope_cb.get())]
                    fun_facts.add_parent_fact(val, chosen_child)
                    try:
                        appwrite_client.sync_fun_facts_now()
                    except Exception:
                        pass
                    refresh_facts_list()
                    p.destroy()

                save_btn = btn(body, lang.t("facts_add_btn"), save, th.ACCENT)
                save_btn.pack(fill="x", ipady=8)
                txt.focus_set()

            _popup(lang.t("facts_add_btn"), 380, 340, build)

        add_row = tk.Frame(pad, bg=th.BG)
        add_row.pack(fill="x", pady=(6, 0))
        btn(add_row, lang.t("facts_add_btn"), open_add_fact_popup, th.ACCENT,
            outline=True, icon_key="add").pack(ipadx=10, ipady=5)

        refresh_facts_list()

    def _build_devices_section(self, pad, card, btn, lbl, _popup, win):
        """Sekcja Panelu Rodzica (tylko konto rodzica): zawiera WYŁĄCZNIE
        przycisk „Zmień połączenie z Appwrite” (kreator OAuth Appwrite,
        patrz appwrite_wizard.py) i krótką informację o stanie połączenia.
        Lista „połączonych urządzeń” została stąd usunięta - apka mobilna
        loguje się bezpośrednio własnym kontem Appwrite, bez parowania.

        To TU (a nie w ustawieniach podstawowych) rodzic pierwszy raz
        podłącza Appwrite, jeśli pominął to w kreatorze startowym.

        Przycisk jest rysowany PIERWSZY i niezależnie od reszty: jeśli
        cokolwiek poniżej się nie powiedzie (np. odczyt konfiguracji),
        sekcja pokazuje komunikat z przyczyną (i zapisuje ją w
        app_debug.log), a przycisk i tak zostaje na ekranie."""
        th = Theme()

        anchor = tk.Frame(pad, bg=th.BG, height=1)
        anchor.pack(fill="x")
        self._last_section_anchor = anchor

        tk.Frame(pad, bg=th.BG, height=28).pack()
        tk.Frame(pad, bg=th.SEP, height=1).pack(fill="x")
        tk.Frame(pad, bg=th.BG, height=18).pack()

        tk.Label(pad, text=lang.t("devices_title"), bg=th.BG, fg=th.TEXT,
                 font=("Segoe UI", 19, "bold"), anchor="w").pack(fill="x")
        tk.Label(pad, text=lang.t("devices_subtitle"), bg=th.BG, fg=th.MUTED,
                 font=("Segoe UI", 10), anchor="w", wraplength=640,
                 justify="left").pack(fill="x", pady=(2, 12))

        button_row = tk.Frame(pad, bg=th.BG)
        button_row.pack(fill="x", pady=(0, 12))
        body_wrap = tk.Frame(pad, bg=th.BG)      # tu ląduje komunikat o stanie
        body_wrap.pack(fill="x")

        try:
            self._fill_devices_section(pad, card, btn, _popup, win, th, button_row, body_wrap)
        except Exception as e:
            try:
                import debug_log
                debug_log.log("tray_app:build_devices_section", e)
            except Exception:
                pass
            icons.text_label(body_wrap, "warning", str(e), size=14, fg=th.RED, bg=th.BG,
                     font=("Segoe UI", 9), anchor="w", wraplength=640,
                     justify="left").pack(fill="x")

    def _fill_devices_section(self, pad, card, btn, _popup, win, th, button_row, body_wrap):
        try:
            cfg = appwrite_client._load_config()
        except Exception:
            cfg = {}
        project_url = (cfg.get("project_url") or "").strip()
        connected = bool(project_url) and bool((cfg.get("project_id") or "").strip()) and \
            bool(cfg.get("has_credentials") or cfg.get("secrets_blob") or cfg.get("session_secret"))

        # ---- „Zmień połączenie z Appwrite” ------------------------------
        def open_change_appwrite():
            import appwrite_wizard

            def on_finish(res, wiz):
                old_cfg = dict(appwrite_client._load_config())
                # Ten sam adres API obsługuje wiele projektów Appwrite - o
                # „innej bazie” decyduje para (adres, Project ID).
                old_url = (old_cfg.get("project_url") or "").strip().rstrip("/")
                old_pid = (old_cfg.get("project_id") or "").strip()
                new_url = res["project_url"].strip().rstrip("/")
                new_pid = (res.get("project_id") or "").strip()
                needs_migration = bool(old_url) and (old_url, old_pid) != (new_url, new_pid)

                if needs_migration and not messagebox.askyesno(
                        lang.t("ok"), lang.t("fbw_change_confirm"), parent=wiz.win):
                    wiz.set_message("")
                    return

                wiz.set_busy(lang.t("fbw_migrating") if needs_migration else lang.t("saving"))

                def finish_ui(outcome):
                    if needs_migration and not outcome.get("ok"):
                        # Nic nie zostało skasowane (patrz appwrite_client.migrate).
                        if not messagebox.askyesno(
                                lang.t("ok"), lang.t("fbw_migrate_failed"), parent=wiz.win):
                            wiz.set_message("")
                            return
                    try:
                        appwrite_wizard.commit_config(res)
                    except Exception as e:
                        messagebox.showerror(lang.t("ok"), lang.t("sbw_err_broker") + f"\n({e})", parent=wiz.win)
                        wiz.set_message("")
                        return
                    msg = lang.t("fbw_changed_restart")
                    if needs_migration and outcome.get("ok") and not outcome.get("wiped"):
                        msg = lang.t("fbw_wipe_partial") + "\n\n" + msg
                    messagebox.showinfo(lang.t("ok"), msg, parent=wiz.win)
                    wiz.win.destroy()
                    win.destroy()
                    restart_app()

                def work():
                    outcome = {"ok": True, "wiped": True}
                    if needs_migration:
                        try:
                            outcome = appwrite_client.migrate(old_cfg, res)
                        except Exception:
                            outcome = {"stage": "read", "ok": False, "wiped": False}
                    try:
                        wiz.win.after(0, lambda: finish_ui(outcome))
                    except Exception:
                        pass
                threading.Thread(target=work, daemon=True).start()

            appwrite_wizard.open_window(win, th, on_finish)

        btn(button_row, lang.t("sbw_change_btn"), open_change_appwrite, th.ACCENT,
            outline=True).pack(side="left", ipadx=10, ipady=5)

        # ---- informacja pod przyciskiem ----------------------------------
        if not connected:
            tk.Label(body_wrap, text=lang.t("devices_no_appwrite"), bg=th.BG, fg=th.MUTED,
                     font=("Segoe UI", 9), anchor="w", wraplength=640,
                     justify="left").pack(fill="x")
            return

        # Stan sesji: ostrzeżenie PRZED wygaśnięciem (odnowienie = ten sam
        # przycisk „Zmień połączenie”, jedno kliknięcie), a nie dopiero po awarii.
        try:
            status = appwrite_client.connection_status()
        except Exception:
            status = {"state": "ok"}
        warn = {"expiring": lang.t("conn_expiring").format(days=status.get("days_left")),
                "renewal_failed": lang.t("conn_renewal_failed"),
                "expired": lang.t("conn_expired"),
                "paused": lang.t("conn_paused")}.get(status.get("state"))
        if warn:
            icons.text_label(body_wrap, "warning", warn, size=14, fg=th.RED, weight="bold", bg=th.BG, font=("Segoe UI", 9, "bold"),
                     anchor="w", wraplength=640, justify="left").pack(fill="x", pady=(0, 4))
        elif status.get("state") not in (None, "not_configured"):
            mode = "conn_mode_auto" if status.get("auto_renew") else "conn_mode_manual"
            tk.Label(body_wrap, text=lang.t(mode), bg=th.BG, fg=th.MUTED, font=("Segoe UI", 8),
                     anchor="w").pack(fill="x", pady=(0, 4))

        # Apka mobilna loguje się bezpośrednio własnym kontem Appwrite -
        # nie ma tu już kodu parowania/QR ani listy urządzeń (patrz
        # appwrite_client.py).
        tk.Label(body_wrap, text=lang.t("devices_appwrite_note"), bg=th.BG, fg=th.MUTED,
                 font=("Segoe UI", 9), anchor="w", wraplength=640,
                 justify="left").pack(fill="x")

    def _build_licenses_section(self, pad, card, btn):
        th = Theme()

        tk.Label(pad, text=lang.t("licenses_title"), bg=th.BG, fg=th.TEXT,
                 font=("Segoe UI", 19, "bold"), anchor="w").pack(fill="x")
        tk.Label(pad, text=lang.t("licenses_subtitle"), bg=th.BG, fg=th.MUTED,
                 font=("Segoe UI", 10), anchor="w", wraplength=680,
                 justify="left").pack(fill="x", pady=(2, 18))

        def open_link(url):
            try:
                if not webbrowser.open_new_tab(url):
                    raise OSError("The default browser did not open the link.")
            except Exception as exc:
                messagebox.showerror(
                    lang.t("ok"),
                    f"{lang.t('licenses_open_failed')}\n{exc}",
                    parent=pad.winfo_toplevel(),
                )

        def open_local_file(path):
            try:
                if not os.path.isfile(path):
                    raise FileNotFoundError(path)
                if sys.platform == "win32":
                    os.startfile(path)
                else:
                    subprocess.Popen(["xdg-open", path])
            except Exception as exc:
                messagebox.showerror(
                    lang.t("ok"),
                    f"{lang.t('licenses_open_failed')}\n{exc}",
                    parent=pad.winfo_toplevel(),
                )

        def section(title, details):
            box = card(pad, padx=20, pady=16)
            box.pack(fill="x", pady=(0, 12))
            tk.Label(box, text=title, bg=th.CARD, fg=th.TEXT,
                     font=("Segoe UI", 12, "bold"), anchor="w").pack(fill="x")
            tk.Label(box, text=details, bg=th.CARD, fg=th.MUTED,
                     font=("Segoe UI", 9), anchor="w", wraplength=660,
                     justify="left").pack(fill="x", pady=(5, 12))
            return box

        phosphor_box = section(
            "Phosphor Icons - MIT License",
            lang.t("licenses_phosphor_details"),
        )
        phosphor_links = tk.Frame(phosphor_box, bg=th.CARD)
        phosphor_links.pack(fill="x")
        btn(phosphor_links, lang.t("licenses_view_bundled_license"),
            lambda: open_local_file(os.path.join(
                paths.ASSETS_DIR, "fonts", "PHOSPHOR_LICENSE.txt")),
            th.ACCENT, outline=True).pack(side="left", padx=(0, 8))
        btn(phosphor_links, lang.t("licenses_view_project"),
            lambda: open_link("https://phosphoricons.com/"),
            th.ACCENT, outline=True).pack(side="left")

        dependencies_box = section(
            lang.t("licenses_dependencies_title"),
            lang.t("licenses_dependencies_details"),
        )
        for name, license_name, license_url in LICENSE_DEPENDENCIES:
            row = tk.Frame(dependencies_box, bg=th.CARD)
            row.pack(fill="x", pady=5)

            info = tk.Frame(row, bg=th.CARD)
            info.pack(side="left", fill="x", expand=True)
            tk.Label(info, text=name, bg=th.CARD, fg=th.TEXT,
                     font=("Segoe UI", 10, "bold"), anchor="w").pack(anchor="w")
            tk.Label(info, text=license_name, bg=th.CARD, fg=th.MUTED,
                     font=("Segoe UI", 9), anchor="w").pack(anchor="w", pady=(1, 0))

            btn(row, lang.t("licenses_view_license"),
                lambda url=license_url: open_link(url),
                th.ACCENT, outline=True).pack(side="right", padx=(12, 0))

        sound_box = section(
            MIXKIT_SOUND["title"] + " - Mixkit",
            lang.t("licenses_sound_details", license=MIXKIT_SOUND["license"]),
        )
        sound_links = tk.Frame(sound_box, bg=th.CARD)
        sound_links.pack(fill="x")
        btn(sound_links, lang.t("licenses_view_source"),
            lambda: open_link(MIXKIT_SOUND["source_url"]),
            th.ACCENT, outline=True).pack(side="left", padx=(0, 8))
        btn(sound_links, lang.t("licenses_view_license"),
            lambda: open_link(MIXKIT_SOUND["license_url"]),
            th.ACCENT, outline=True).pack(side="left")
