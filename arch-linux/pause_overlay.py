import tkinter as tk
import sys
import threading
import time
import tk_manager
import lang
import icons
import kiosk_block
from lock_overlay import (PIL_OK, _enum_monitors, _is_wayland_session,
                          capture_desktop_image, blur_desktop_image,
                          make_underwater_background, _round_widget,
                          _activate_window_via_kwin)

try:
    from PIL import Image, ImageDraw, ImageTk
except Exception:
    pass


def _log(context, exc=None):
    """Log do app_debug.log - w aplikacji okienkowej `print` przepada, więc
    bez tego nie da się ustalić, czemu pauza się nie pokazała."""
    try:
        import debug_log
        debug_log.log(context, detail=str(exc) if exc is not None else None)
    except Exception:
        if exc is not None:
            print(f"[PauseOverlay] {context}: {exc}")


class PauseOverlay:
    """Ekran pełnoekranowy pokazywany, gdy dziecko samo wstrzyma używanie
    (przycisk „Wstrzymaj używanie” w ikonie zasobnika). W przeciwieństwie do
    LockOverlay (blokada po przekroczeniu limitu) NIE wymaga PINu - to
    dobrowolna przerwa dziecka, a nie kara. Jedyna akcja to przycisk
    „Wznów”. Licznik czasu jest w tym czasie zatrzymany (patrz
    TrayApp._pause_usage / timer.set_paused w tray_app.py) - czas
    spędzony na tym ekranie NIE liczy się do dziennego limitu.

    Pauza MUSI jednak realnie blokować komputer, a nie tylko rysować okno:
    bez kiosk_block dziecko mogło przełączyć się Alt+Tabem do przeglądarki
    i korzystać z komputera bez zużywania limitu. Dlatego ten overlay, tak
    jak LockOverlay, chowa pasek zadań i przechwytuje skróty powłoki.
    Okno obejmuje cały pulpit wirtualny (wszystkie monitory), a nie tylko
    ekran główny - inaczej drugi monitor zostawał odsłonięty."""

    _active = None
    _active_lock = threading.Lock()

    ACCENT = "#f59e0b"
    ACCENT_RGBA = (245, 158, 11, 255)
    CARD_BG = "#0f172a"

    def __init__(self, on_resume_callback=None, remaining_str=None,
                 on_failed_callback=None):
        self.on_resume_callback = on_resume_callback
        self.on_failed_callback = on_failed_callback
        self.remaining_str = remaining_str
        self._win = None
        self._resumed = False
        self._bg_photo = None
        self._bg_img = None
        self._done = None
        self._kiosk_locked = False
        self._closed = False
        self._card_corners = []
        self._card_edges = []
        self._card_corner_job = None
        self._card_corner_geom = None

    def show(self):
        with PauseOverlay._active_lock:
            existing = PauseOverlay._active
            if existing is not None:
                alive = existing._is_alive()
                if not alive and existing._win is not None:
                    # Okno istnieje, ale nie jest widoczne - zamykamy je,
                    # żeby nie trzymało globalnego grab-u (blokowałby mysz
                    # i klawiaturę w panelu admina).
                    existing._closed = True
                    try:
                        tk_manager.schedule(existing._close)
                    except Exception:
                        try:
                            existing._close()
                        except Exception:
                            pass
                if alive:
                    self._done = threading.Event()
                    self._done.set()
                    try:
                        tk_manager.schedule(existing._bring_to_front)
                    except Exception:
                        pass
                    return
                # Nakładka „wisi” w rejestrze, ale jej okno już nie istnieje
                # (np. kompozytor je zamknął). Wcześniej ten wpis zostawał na
                # zawsze i KAŻDE kolejne „Wstrzymaj używanie” kończyło się
                # natychmiastowym powrotem - bez okna i bez informacji.
                _log("pause_overlay.stale_active_cleared")
                PauseOverlay._active = None
            PauseOverlay._active = self

        if self._closed:
            with PauseOverlay._active_lock:
                if PauseOverlay._active is self:
                    PauseOverlay._active = None
            if self._done:
                self._done.set()
            return

        # Blokada powłoki musi być włączona ZANIM pojawi się okno, żeby nie
        # zostawić ani ułamka sekundy na kliknięcie w pasek zadań / Start.
        try:
            kiosk_block.lock()
            self._kiosk_locked = True
        except Exception as e:
            _log("pause_overlay.kiosk_lock", e)

        if self._closed:
            self._close()
            return

        # NAPRAWA: zrzut ekranu powstał WTEDY dopiero w tle (po pokazaniu
        # okna). Wcześniej `take_blurred_screenshot()` (Spectacle/grim/... z
        # timeoutem po kilka sekund każdy) wykonywał się PRZED utworzeniem
        # okna - kliknięcie „Wstrzymaj używanie” przez wiele sekund nie dawało
        # żadnego efektu. Dodatkowo błąd rysowania tła wywalał cały overlay
        # (okno nigdy się nie pokazywało, a licznik wracał do pracy), co
        # wyglądało dokładnie jak „przycisk nic nie robi”.
        self._done = threading.Event()

        # Zrzut pulpitu MUSI powstać, ZANIM okno pauzy będzie widoczne -
        # inaczej Spectacle/grim fotografują nasze własne, nieprzezroczyste
        # okno i „tło” wychodzi jako jednolity ciemny prostokąt (objaw:
        # „mimo że pauza działa, nie robi się zdjęcie w tle”). Zrzut
        # startuje więc od razu, a budowę okna zaczynamy najpóźniej po
        # 1,2 s - zwykle zdąży (0,3-1 s) i okno pojawia się razem
        # z rozmytym pulppitem. Zrzut wykonany PO zmapowaniu okna jest
        # odrzucany (`_apply_captured`), bo zawierałby samą pauzę.
        self._raw = None
        self._raw_at = None
        self._mapped_at = None
        self._raw_ready = threading.Event()
        if PIL_OK:
            threading.Thread(target=self._capture_raw, daemon=True,
                             name="PauseCapture").start()
        else:
            self._raw_ready.set()

        def _build():
            if self._closed:
                self._done.set()
                return
            try:
                self._raw_ready.wait(1.2)
            except Exception:
                pass
            self._mapped_at = time.monotonic()
            try:
                self._create(None)
            except Exception as e:
                _log("pause_overlay.build_failed", e)
                self._fail()
                return
            # Tło dokładamy po pokazaniu karty z przyciskiem.
            threading.Thread(target=self._apply_captured, daemon=True,
                             name="PauseBackground").start()

        try:
            tk_manager.schedule(_build)
        except Exception as e:
            _log("pause_overlay.schedule_failed", e)
            self._fail()
            return
        # `_done` jest ustawiane dopiero przy zamknięciu, więc czekamy na
        # pierwsze okno z limitem czasu. Gdy Tk jest zablokowany i okno nigdy
        # nie powstanie, przycisk nie może zostawić licznika na zawsze w
        # stanie „paused” - wtedy sami wracamy do pracy.
        try:
            self._done.wait(10.0)
        except Exception:
            pass
        if not self._done.is_set():
            alive = False
            try:
                alive = bool(tk_manager.call(self._is_alive, timeout=2.0))
            except Exception:
                alive = False
            if not alive:
                _log("pause_overlay.build_timeout")
                self._fail()
                return
        self._done.wait()

    def _capture_raw(self):
        """Zrzut pulpitu w tle - wynik zapisujemy razem z czasem wykonania.

        Czas jest potrzebny, żeby odrzucić zrzut zrobiony już po pojawieniu
        się okna pauzy (fotografowałby nasze własne okno). Przy świeżym
        starcie pierwsza próba bywa pusta - ponawiamy ją raz."""
        raw = None
        try:
            raw = capture_desktop_image()
            if raw is None and not self._closed:
                time.sleep(0.25)
                raw = capture_desktop_image()
        except Exception as e:
            _log("pause_overlay.capture_failed", e)
        finally:
            self._raw = raw
            self._raw_at = time.monotonic()
            self._raw_ready.set()

    def _apply_captured(self):
        """Nakłada rozmyty pulpit pod kartę pauzy.

        Tylko zrzut zrobiony PRZED zmapowaniem okna nadaje się do użycia -
        późniejszy zawiera okno pauzy (ciemny prostokąt), więc zamiast
        niego bierzemy tapetę pulpitu, a gdy i jej nie ma, awaryjne tło
        wodne.
        """
        if not PIL_OK or self._closed or self._resumed:
            return
        raw = self._raw
        at = self._raw_at
        mapped = self._mapped_at
        if raw is None or at is None or mapped is None or at > mapped:
            self._fallback_wallpaper()
            return
        try:
            blurred = blur_desktop_image(raw)
        except Exception as e:
            _log("pause_overlay.background_failed", e)
            self._fallback_wallpaper()
            return
        if self._closed or self._resumed:
            return
        try:
            tk_manager.schedule(lambda: self._apply_blurred(blurred))
        except Exception as e:
            _log("pause_overlay.background_schedule", e)

    def _fallback_wallpaper(self):
        """Tapeta pulpitu jako tło, gdy zrzut ekranu jest bezużyteczny.
        Gdy i tapety nie ma (np. świeży start bez pliku tapety), powstaje
        awaryjne tło wodne - takie samo jak na ekranie blokady."""
        try:
            import lock_overlay
            wallpaper = lock_overlay._kde_wallpaper_image()
        except Exception:
            wallpaper = None
        if wallpaper is None:
            size = getattr(self, "_bg_size", None)
            if size is not None:
                try:
                    wallpaper = make_underwater_background(size[0], size[1])
                except Exception as e:
                    _log("pause_overlay.underwater_failed", e)
                    wallpaper = None
        if wallpaper is None:
            _log("pause_overlay.background_missing",
                 "brak zrzutu i tapety - zostaje gradient")
            return
        try:
            blurred = blur_desktop_image(wallpaper)
        except Exception as e:
            _log("pause_overlay.background_failed", e)
            return
        if self._closed or self._resumed:
            return
        try:
            tk_manager.schedule(lambda: self._apply_blurred(blurred))
        except Exception:
            pass

    def _apply_blurred(self, blurred):
        """Nakłada rozmyty pulpit pod kartę pauzy. Błąd tutaj NIE może
        zamykać overlayu - karta z „Wznów” jest ważniejsza niż tło."""
        if self._closed or self._resumed:
            return
        canvas = getattr(self, "_bg_canvas", None)
        paint = getattr(self, "_paint_background", None)
        if canvas is None or paint is None:
            return
        try:
            paint(blurred)
        except Exception as e:
            _log("pause_overlay.background_paint", e)

    def _is_alive(self):
        """Czy overlay jest realnie widoczny? Samo `winfo_exists` nie
        wystarcza - okno może istnieć, ale być niezmapowane lub ukryte
        przez kompozytor; wtedy trzyma globalny grab i blokuje wejście
        w innych oknach (panel admina staje się nieklikalny)."""
        try:
            return bool(self._win and self._win.winfo_exists()
                        and not self._closed and self._win.winfo_viewable())
        except Exception:
            return False

    def _bring_to_front(self):
        if self._win:
            try:
                self._win.deiconify()
                self._win.attributes("-topmost", True)
                self._win.lift()
            except Exception:
                pass

    def _virtual_screen(self, root):
        """Zwraca (x, y, szerokość, wysokość, monitor_główny) całego
        pulpitu wirtualnego. Gdy system nie poda monitorów, zostaje sam
        ekran Tk (bez zmiany zachowania na nieobsługiwanej platformie)."""
        monitors = []
        try:
            monitors = _enum_monitors() or []
        except Exception:
            monitors = []
        if monitors:
            left = min(m["left"] for m in monitors)
            top = min(m["top"] for m in monitors)
            right = max(m["right"] for m in monitors)
            bottom = max(m["bottom"] for m in monitors)
            primary = next((m for m in monitors if m.get("primary")),
                           monitors[0])
            return left, top, right - left, bottom - top, primary
        sw = root.winfo_screenwidth()
        sh = root.winfo_screenheight()
        return 0, 0, sw, sh, {
            "left": 0, "top": 0, "right": sw, "bottom": sh,
            "primary": True,
        }

    def _create(self, blurred=None):
        if self._closed:
            if self._done:
                self._done.set()
            return
        root = tk_manager.get_root()
        vx, vy, vw, vh, primary = self._virtual_screen(root)
        if vw <= 0 or vh <= 0:
            raise RuntimeError("nieprawidłowy rozmiar pulpitu")

        win = tk_manager.create_toplevel(root)
        self._win = win
        if self._closed:
            try:
                win.destroy()
            except Exception:
                pass
            self._win = None
            if self._done:
                self._done.set()
            return
        if sys.platform != "win32":
            # Tytuł pozwala kompozytorowi (KWin) aktywować to okno po
            # captionie - okno XWayland utworzone z procesu w zasobniku nie
            # dostaje fokusu samo i wtedy żaden klawisz do niego nie trafia.
            win.title("Jellyfish Pause")

        # Wspólne ustawienie „blokada, nie okno” (bez ramki, poza paskiem
        # zadań i Alt+Tabem, zawsze na wierzchu) - kwin_kiosk.
        try:
            import kwin_kiosk
            kwin_kiosk.prepare_window(win, "Jellyfish Pause",
                                      f"{vw}x{vh}+{vx}+{vy}",
                                      win32=(sys.platform == "win32"))
        except Exception:
            win.geometry(f"{vw}x{vh}+{vx}+{vy}")
            wayland = sys.platform != "win32" and _is_wayland_session()
            if sys.platform == "win32" or not wayland:
                win.overrideredirect(True)
            else:
                win.overrideredirect(False)
                win.attributes("-fullscreen", True)
            win.attributes("-topmost", True)
        win.configure(bg="#0f0f1a")
        win.protocol("WM_DELETE_WINDOW", lambda: None)
        # Budujemy okno niewidoczne (alpha 0) i pokazujemy je dopiero po
        # narysowaniu zaokraglonych rogow karty - inaczej widac, jak rogi
        # "formatuja sie" tuz po otwarciu ekranu wstrzymania.
        revealed = False
        try:
            win.attributes("-alpha", 0.0)
        except Exception:
            revealed = True

        bg_canvas = tk.Canvas(win, width=vw, height=vh,
                              highlightthickness=0, bg="#0f0f1a")
        bg_canvas.pack(fill="both", expand=True)
        self._bg_canvas = bg_canvas
        self._bg_size = (vw, vh)

        pw = max(1, primary["right"] - primary["left"])
        ph = max(1, primary["bottom"] - primary["top"])
        CARD_W = min(440, max(260, pw - 40))
        cx = primary["left"] - vx + pw // 2
        card_y = primary["top"] - vy + max(30, (ph - 430) // 2)

        card = tk.Frame(win, bg=self.CARD_BG, bd=0,
                        highlightbackground=self.ACCENT,
                        highlightthickness=2, relief="flat")
        self._card_item_id = bg_canvas.create_window(
            cx, card_y, window=card, width=CARD_W, anchor="n")
        self._card_widget = card
        self._card_width = CARD_W
        card.bind("<Configure>", self._schedule_card_corners, add="+")
        win.after(150, self._refresh_card_corners)

        def row(text, color="#94a3b8", size=10, bold=False, pady=(4, 2)):
            f = ("Segoe UI", size, "bold") if bold else ("Segoe UI", size)
            tk.Label(card, text=text, bg=self.CARD_BG, fg=color,
                     font=f).pack(pady=pady)

        def sep():
            tk.Frame(card, bg="#1e293b", height=1).pack(
                fill="x", padx=20, pady=10)

        icons.label(card, "pause-circle", 64, self.ACCENT, "fill",
                    bg=self.CARD_BG).pack(pady=(26, 4))
        row(lang.t("pause_title"), "#f1f5f9", 18, bold=True, pady=(0, 2))
        tk.Label(card, text=lang.t("pause_subtitle"), bg=self.CARD_BG,
                 fg="#64748b", font=("Segoe UI", 11),
                 wraplength=max(200, CARD_W - 60), justify="center").pack(
                     pady=(0, 10), padx=30)

        sep()

        if self.remaining_str:
            pill = tk.Frame(card, bg="#1e293b")
            pill.pack(pady=(4, 14))
            tk.Label(pill, text=lang.t("pause_time_frozen", t=self.remaining_str),
                     bg="#1e293b", fg=self.ACCENT,
                     font=("Segoe UI", 10, "bold")).pack(padx=18, pady=8)
            _round_widget(pill, radius=14, bg=self.CARD_BG)
        else:
            tk.Frame(card, bg=self.CARD_BG, height=10).pack()

        def resume(event=None):
            if self._resumed:
                return
            self._resumed = True
            if self.on_resume_callback:
                threading.Thread(target=self.on_resume_callback,
                                 daemon=True).start()
            self._close()

        resume_btn = tk.Button(card, text=lang.t("pause_resume_btn"),
                               command=resume,
                               bg="#16a34a", fg="white",
                               font=("Segoe UI", 12, "bold"),
                               relief="flat", cursor="hand2",
                               activebackground="#15803d",
                               activeforeground="white",
                               bd=0, highlightthickness=0)
        resume_btn.pack(fill="x", ipady=10, padx=40, pady=(0, 14))
        _round_widget(resume_btn, radius=10, bg=self.CARD_BG)

        tk.Label(card, text=lang.t("lock_footer"), bg=self.CARD_BG,
                 fg="#334155", font=("Segoe UI", 9)).pack(pady=(0, 14))

        # Tło jest tylko ozdobą - nakładamy je PO zbudowaniu karty, żeby
        # jakikolwiek problem ze zrzutem/rozmyciem nie odebrał dziecku
        # przycisku „Wznów”.
        if blurred is not None:
            self._apply_blurred(blurred)

        for key in ["<Escape>", "<Alt-Tab>", "<Alt-F4>",
                    "<Control-Escape>", "<Super_L>", "<Super_R>",
                    "<Control-w>", "<Control-W>"]:
            win.bind(key, lambda e: "break")

        win.bind("<Return>", resume)

        def keep_on_top():
            if self._win and not self._resumed:
                try:
                    need = True
                    if sys.platform != "win32":
                        # Bezwarunkowy lift co 400 ms kazał kompozytorowi
                        # podnosić okno w kółko (mruganie całego ekranu).
                        try:
                            need = self._win.focus_displayof() is None
                        except Exception:
                            need = True
                    if need:
                        self._win.attributes("-topmost", True)
                        self._win.lift()
                    self._win.after(400, keep_on_top)
                except Exception:
                    pass
        win.after(400, keep_on_top)

        def _install_grab(attempt=0):
            if not self._win or self._resumed:
                return
            try:
                if sys.platform != "win32" and self._win.focus_displayof() is None:
                    self._win.lift()
                    self._win.focus_force()
            except Exception:
                pass
            # Grab tylko na realnie widocznym oknie - grab na oknie, którego
            # użytkownik nie widzi, zjadałby wszystkie kliknięcia i klawisze
            # (objaw: „nie da się kliknąć w pole PIN-u” w panelu admina).
            try:
                visible = bool(self._win.winfo_viewable())
            except Exception:
                visible = False
            if not visible:
                if attempt < 12:
                    try:
                        self._win.after(300, lambda: _install_grab(attempt + 1))
                    except Exception:
                        pass
                return
            try:
                # Na X11 globalny grab odbiera klawiaturę i mysz menedżerowi
                # okien, więc Alt+Tab nie przełączy dziecka do innej
                # aplikacji. Na Waylandzie (XWayland) może nie objąć
                # klientów natywnych - tam pełny kiosk nadal wymaga sesji
                # sway + XWayland. Grab potrafi się nie udać tuż po
                # pokazaniu okna, więc próbujemy kilka razy.
                if sys.platform == "win32":
                    self._win.grab_set()
                elif self._win.grab_current() is None:
                    self._win.grab_set_global()
            except Exception:
                if attempt < 12:
                    try:
                        self._win.after(300, lambda: _install_grab(attempt + 1))
                    except Exception:
                        pass
        # Grab od razu: okno jest już widoczne (zrzut tła powstaje PRZED
        # jego zmapowaniem, patrz show()).
        self._install_grab_fn = _install_grab
        _install_grab()

        # Fokus: okno utworzone przez proces siedzący w zasobniku nie dostaje
        # go od kompozytora (KWin blokuje „kradzież” fokusu). Bez tego klika
        # się w przycisk, ale klawiatura (Esc/Enter) idzie w próżnię.
        def _focus_soon(attempt=0):
            if not self._win or self._resumed:
                return
            try:
                self._win.lift()
                self._win.attributes("-topmost", True)
                self._win.focus_force()
            except Exception:
                pass
            if sys.platform != "win32":
                try:
                    _activate_window_via_kwin("Jellyfish Pause")
                except Exception:
                    pass
            if attempt < 2:
                try:
                    self._win.after(400, lambda: _focus_soon(attempt + 1))
                except Exception:
                    pass
        try:
            win.wait_visibility()
        except Exception:
            pass

        try:
            _log("pause_overlay.window_created", win.winfo_geometry())
        except Exception:
            pass
        # KWin: zdejmij ramkę/wpis w pasku zadań i aktywuj okno.
        try:
            import kwin_kiosk
            kwin_kiosk.enforce_async(win, "Jellyfish Pause")
        except Exception:
            pass
        _focus_soon()

        # Wycentruj karte wedlug jej RZECZYWISTEJ wysokosci i narysuj
        # zaokraglone rogi PRZED pierwszym pokazaniem okna - inaczej widac,
        # jak karta i rogi "formatuja sie" tuz po otwarciu ekranu pauzy.
        def _recenter_and_refresh():
            try:
                card.update_idletasks()
                ch = card.winfo_height()
                if ch <= 2:
                    ch = card.winfo_reqheight()
                if ch > 2:
                    canvas_y = primary["top"] - vy + max(30, (ph - ch) // 2)
                    bg_canvas.coords(self._card_item_id, cx, canvas_y)
                    self._card_corner_geom = None
                self._refresh_card_corners()
            except Exception:
                pass

        def _show_formatted():
            _recenter_and_refresh()
            if not revealed:
                try:
                    win.attributes("-alpha", 1.0)
                    win.attributes("-topmost", True)
                    win.lift()
                except Exception:
                    pass

        # Chwila na ustabilizowanie sie geometrii karty (pierwszy pomiar
        # potrafi roznic sie o kilka pikseli), wciaz przy alpha 0.
        try:
            win.update_idletasks()
            _recenter_and_refresh()
            win.after(80, _show_formatted)
        except Exception:
            _show_formatted()

    def _paint_background(self, blurred):
        canvas = getattr(self, "_bg_canvas", None)
        size = getattr(self, "_bg_size", None)
        if canvas is None or size is None:
            return
        img = blurred.resize(size)
        photo = ImageTk.PhotoImage(img)
        self._bg_img = img
        self._bg_photo = photo
        canvas.delete("bg")
        canvas.create_image(0, 0, image=photo, anchor="nw", tags="bg")
        canvas.tag_lower("bg")
        try:
            self._card_corner_geom = None
            self._refresh_card_corners()
        except Exception:
            pass

    def _schedule_card_corners(self, event=None):
        win = getattr(self, "_win", None)
        card = getattr(self, "_card_widget", None)
        if win is None or card is None:
            return
        try:
            if not card.winfo_exists():
                return
            geom = (card.winfo_width(), card.winfo_height(),
                    *self._bg_canvas.coords(self._card_item_id))
        except Exception:
            return
        if geom == getattr(self, "_card_corner_geom", None):
            return
        try:
            if self._card_corner_job:
                win.after_cancel(self._card_corner_job)
        except Exception:
            pass
        try:
            self._card_corner_job = win.after(40, self._refresh_card_corners)
        except Exception:
            self._card_corner_job = None

    def _refresh_card_corners(self):
        """Zaokrągla rogi karty pauzy, zachowując rozmyte tło pod nimi
        (ten sam mechanizm co na ekranie blokady)."""
        self._card_corner_job = None
        card = getattr(self, "_card_widget", None)
        crop = getattr(self, "_bg_img", None)
        canvas = getattr(self, "_bg_canvas", None)
        if card is None or crop is None or canvas is None or not PIL_OK:
            return
        try:
            if not card.winfo_exists() or not canvas.winfo_exists():
                return
            card.update_idletasks()
            cw = card.winfo_width() or self._card_width
            ch = card.winfo_height()
            coords = canvas.coords(self._card_item_id)
            if ch <= 2 or len(coords) < 2:
                return
            left = int(coords[0] - cw / 2)
            top = int(coords[1])
        except Exception:
            return
        self._card_corner_geom = (cw, ch, left, top)
        try:
            card.configure(highlightthickness=0)
        except Exception:
            pass
        for lbl in getattr(self, "_card_corners", []):
            try:
                lbl.destroy()
            except Exception:
                pass
        for edge in getattr(self, "_card_edges", []):
            try:
                edge.destroy()
            except Exception:
                pass
        self._card_corners = []
        self._card_edges = []

        r = 20
        size = r + 2
        for ex, ey, ew, eh in ((0, 0, cw, 2), (0, ch - 2, cw, 2),
                               (0, 0, 2, ch), (cw - 2, 0, 2, ch)):
            try:
                edge = tk.Frame(card, bg=self.ACCENT, bd=0,
                                highlightthickness=0)
                edge.place(x=ex, y=ey, width=ew, height=eh)
                tk.Misc.lift(edge)
                self._card_edges.append(edge)
            except Exception:
                pass
        specs = (("nw", 0, 0, 180), ("ne", cw - size, 0, 270),
                 ("sw", 0, ch - size, 90), ("se", cw - size, ch - size, 0))
        for name, x, y, start in specs:
            box = (left + x, top + y, left + x + size, top + y + size)
            if (box[0] < 0 or box[1] < 0 or box[2] > crop.width
                    or box[3] > crop.height):
                continue
            try:
                bg_part = crop.crop(box).convert("RGBA")
                card_part = Image.new("RGBA", (size, size),
                                      (15, 23, 42, 255))
                if name == "nw":
                    bbox = (0, 0, 2 * r, 2 * r)
                elif name == "ne":
                    bbox = (size - 2 * r, 0, size, 2 * r)
                elif name == "sw":
                    bbox = (0, size - 2 * r, 2 * r, size)
                else:
                    bbox = (size - 2 * r, size - 2 * r, size, size)
                mask = Image.new("L", (size, size), 0)
                md = ImageDraw.Draw(mask)
                if name == "nw":
                    md.rectangle((0, 0, r, r), fill=255)
                elif name == "ne":
                    md.rectangle((size - r, 0, size, r), fill=255)
                elif name == "sw":
                    md.rectangle((0, size - r, r, size), fill=255)
                else:
                    md.rectangle((size - r, size - r, size, size), fill=255)
                md.ellipse(bbox, fill=0)
                img = Image.composite(bg_part, card_part, mask)
                d = ImageDraw.Draw(img)
                border_rgba = self.ACCENT_RGBA
                d.arc(bbox, start=start, end=start + 90,
                      fill=border_rgba, width=2)
                # Domknij 2-px ramke miedzy lukiem a prostymi krawedziami
                # (wczesniej w miejscu styku byl 1-px ciemny rowek).
                if name == "nw":
                    d.rectangle((r - 1, 0, size - 1, 1), fill=border_rgba)
                    d.rectangle((0, r - 1, 1, size - 1), fill=border_rgba)
                elif name == "ne":
                    d.rectangle((0, 0, size - r, 1), fill=border_rgba)
                    d.rectangle((size - 2, r - 1, size - 1, size - 1),
                                fill=border_rgba)
                elif name == "sw":
                    d.rectangle((0, 0, 1, size - r), fill=border_rgba)
                    d.rectangle((r - 1, size - 2, size - 1, size - 1),
                                fill=border_rgba)
                else:
                    d.rectangle((0, size - 2, size - r, size - 1),
                                fill=border_rgba)
                    d.rectangle((size - 2, 0, size - 1, size - r),
                                fill=border_rgba)
                photo = ImageTk.PhotoImage(img)
                lbl = tk.Label(card, image=photo, bd=0, highlightthickness=0)
                lbl.image = photo
                lbl.place(x=x, y=y, width=size, height=size)
                tk.Misc.lift(lbl)
                self._card_corners.append(lbl)
            except Exception:
                pass

    def _fail(self):
        """Nie udało się zbudować overlayu - nie wolno zostawić licznika
        zatrzymanego na zawsze. Automatycznie wracamy do normalnej pracy
        (bez blokady, bez pauzy)."""
        if self._closed:
            # Overlay został już zamknięty przez ekran blokady / pauzę -
            # spóźniony błąd budowy nie może wznowić licznika pod blokadą.
            return
        if not self._resumed:
            self._resumed = True
            if self.on_resume_callback:
                try:
                    self.on_resume_callback()
                except Exception:
                    pass
            if self.on_failed_callback:
                try:
                    self.on_failed_callback()
                except Exception:
                    pass
        # Zamknięcie okna musi odbyć się w wątku Tk - `_fail` bywa wołane
        # także z wątku pauzy (timeout, wyjątek poza `_build`).
        self._closed = True
        try:
            tk_manager.schedule(self._close)
        except Exception:
            try:
                self._close()
            except Exception:
                pass

    def _close(self):
        self._closed = True
        if self._win:
            try:
                self._win.grab_release()
                self._win.destroy()
            except Exception:
                pass
            self._win = None
        if self._kiosk_locked:
            self._kiosk_locked = False
            try:
                kiosk_block.unlock()
            except Exception as e:
                print(f"[PauseOverlay] kiosk_block.unlock() error: {e}")
        with PauseOverlay._active_lock:
            if PauseOverlay._active is self:
                PauseOverlay._active = None
        if self._done:
            self._done.set()


def close_active_pause():
    """Zamyka aktywny ekran pauzy (jeśli jest), bez ruszania licznika.
    Używane przed pokazaniem ekranu blokady, żeby dwa overlaye nie
    walczyły o grab i klawiaturę."""
    with PauseOverlay._active_lock:
        existing = PauseOverlay._active
    if existing is None:
        return False
    # Najpierw oznacz jako zamknięty, żeby zaplanowany wcześniej _build
    # nie zdążył stworzyć okna pauzy już po pokazaniu ekranu blokady.
    existing._closed = True
    try:
        tk_manager.schedule(existing._close)
    except Exception:
        try:
            existing._close()
        except Exception:
            pass
    return True


def show_pause_overlay(on_resume_callback=None, remaining_str=None,
                       on_failed_callback=None):
    """Pokazuje ekran pauzy w tle. Zwraca wątek.

    Całe ciało jest w try/except: wcześniej jakikolwiek wyjątek w wątku
    (np. przy budowie okna poza `_build`) kończył wątek bez śladu, a licznik
    zostawał zatrzymany - „Wstrzymaj używanie” wyglądało wtedy na martwe
    nie tylko raz, ale i przy każdej kolejnej próbie.
    """
    def _run():
        overlay = None
        try:
            overlay = PauseOverlay(
                on_resume_callback, remaining_str=remaining_str,
                on_failed_callback=on_failed_callback,
            )
            overlay.show()
        except Exception as e:
            _log("pause_overlay.crashed", e)
            if overlay is not None:
                try:
                    overlay._fail()
                except Exception:
                    pass
            elif on_resume_callback:
                try:
                    on_resume_callback()
                except Exception:
                    pass
    t = threading.Thread(target=_run, daemon=True, name="PauseOverlay")
    t.start()
    return t
