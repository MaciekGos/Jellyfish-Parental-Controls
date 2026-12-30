
import tkinter as tk
import sys
import threading
import tk_manager
import lang
import icons
import popup_position

class CountdownToast:

    def __init__(self, seconds: int, on_escape=None, on_done=None,
                 on_add_minute=None):
        self._total   = seconds
        self._remaining = seconds
        self._on_escape = on_escape
        self._on_done   = on_done
        self._on_add_minute = on_add_minute
        self._win       = None
        self._cancelled = False
        self._done_evt  = threading.Event()

    def cancel(self):

        self._cancelled = True
        def _destroy():
            if self._win:
                try: self._win.destroy()
                except Exception: pass
                self._win = None
            self._done_evt.set()
        tk_manager.schedule(_destroy)

    def _add_minute(self, event=None):
        """Przycisk +1 min: zamyka odliczanie i oddaje sterowanie timerowi,
        który dodaje minutę czasu i po jej upływie pokazuje znowu 30→0."""
        if self._cancelled:
            return
        self._cancelled = True
        win = self._win
        def _do():
            if win:
                try: win.destroy()
                except Exception: pass
            self._win = None
            self._done_evt.set()
            if self._on_add_minute:
                threading.Thread(target=self._on_add_minute, daemon=True).start()
        try:
            tk_manager.schedule(_do)
        except Exception:
            _do()

    def show_blocking(self):

        tk_manager.schedule(self._create)
        self._done_evt.wait(timeout=self._total + 5)

    def _create(self):
        # Czas mógł zostać dodany (reset_warnings -> cancel) zanim Tk
        # zdążyło wykonać to zadanie z kolejki. Bez tej kontroli okienko
        # powstałoby już po anulowaniu i zostałoby na ekranie na stałe
        # (tick kończyłby się od razu na `_cancelled`).
        if self._cancelled:
            self._done_evt.set()
            return
        root = tk_manager.get_root()
        # Własny WM_CLASS - patrz komentarz w overlay.ToastPopup: odliczanie
        # jest nakładką, a nie oknem aplikacji.
        win = tk_manager.create_toplevel(root, name="toast",
                                         class_="JellyToast")
        self._win = win
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.attributes("-alpha", 0.96)
        win.protocol("WM_DELETE_WINDOW", lambda: None)
        tk_manager.keep_on_top(win)

        CHROMA = "#010101"
        win.configure(bg=CHROMA)
        # Okno jest override-redirect, więc menedżer okien go nie zarządza
        # (brak ramki, paska zadań, Alt+Tab). Typ „notification” podajemy
        # TYLKO poza KDE: na KDE to zbędna informacja dla kompozytora,
        # która potrafi wywołać jego własną animację powiadomienia.
        if sys.platform != "win32":
            try:
                import kwin_kiosk
                if not kwin_kiosk.is_kde_session():
                    win.attributes("-type", "notification")
            except Exception:
                try:
                    win.attributes("-type", "notification")
                except tk.TclError:
                    pass
        # -transparentcolor jest atrybutem Tk dostępnym tylko na Windows.
        # Na X11/Linux Tk odrzuca go jako nieznany atrybut, co przerywało
        # całe odliczanie 30→0 (okno zostawało puste, a show_blocking
        # czekało do timeoutu). Na Linuxie zostaje zwykłe ciemne tło.
        if sys.platform == "win32":
            try:
                win.attributes("-transparentcolor", CHROMA)
            except tk.TclError:
                pass

        sw = win.winfo_screenwidth()
        sh = win.winfo_screenheight()
        has_extra_btn = self._on_add_minute is not None
        W = min(480 if has_extra_btn else 400, max(280, sw - 40))
        H = min(84, max(64, sh - 40))
        x, y = popup_position.get_popup_position(sw, sh, W, H)
        win.geometry(f"{W}x{H}+{x}+{y}")

        canvas = tk.Canvas(win, width=W, height=H, bg=CHROMA, highlightthickness=0)
        canvas.pack()
        # Przeciaganie za tlo (nie za przycisk +1 min, zeby klikal sie normalnie).
        self._drag = popup_position.PopupDrag(win, [canvas])

        def rrect(x1, y1, x2, y2, r, **kw):
            pts = [x1+r,y1, x2-r,y1, x2,y1, x2,y1+r, x2,y2-r, x2,y2,
                   x2-r,y2, x1+r,y2, x1,y2, x1,y2-r, x1,y1+r, x1,y1]
            return canvas.create_polygon(pts, smooth=True, **kw)

        GREEN = (34, 197, 94)
        RED   = (239, 68, 68)
        GREEN_HEX = "#%02x%02x%02x" % GREEN

        bg_id  = rrect(2, 2, W-2, H-2, 16, fill="#1e1e2e", outline=GREEN_HEX, width=2)
        bar_bg = canvas.create_rectangle(20, H-14, W-20, H-6, fill="#334155", outline="")
        bar_fg = canvas.create_rectangle(20, H-14, W-20, H-6, fill=GREEN_HEX, outline="")
        _ph0 = icons.photo("timer", 22, GREEN_HEX, "bold")
        canvas._icon_ref = _ph0
        row_y = H//2 - 8
        icon_id = canvas.create_image(20, row_y, image=_ph0, anchor="w") if _ph0 is not None else None
        text_id = canvas.create_text(48, row_y, anchor="w",
                                     text=f"{lang.t('countdown_title')} - 30s",
                                     font=("Segoe UI", 12, "bold"), fill="white",
                                     width=max(120, W - 48 - (104 if has_extra_btn else 16)))

        add_btn = None
        if has_extra_btn:
            add_btn = tk.Button(win, text=lang.t("countdown_add_min"),
                                command=self._add_minute,
                                bg="#0f172a", fg=GREEN_HEX,
                                activebackground="#334155", activeforeground="white",
                                font=("Segoe UI", 10, "bold"),
                                relief="flat", bd=0, cursor="hand2",
                                highlightthickness=1,
                                highlightbackground="#22c55e",
                                highlightcolor="#22c55e")
            canvas.create_window(W - 14, row_y, window=add_btn, anchor="e",
                                 width=88, height=38)

        def _smooth_color(remaining, total):
            t = 1.0 - (remaining / total)
            t = max(0.0, min(1.0, t))
            ri = int(GREEN[0] + (RED[0] - GREEN[0]) * t)
            gi = int(GREEN[1] + (RED[1] - GREEN[1]) * t)
            bi = int(GREEN[2] + (RED[2] - GREEN[2]) * t)
            return f"#{ri:02x}{gi:02x}{bi:02x}"

        import time
        import math
        start_t = time.monotonic()
        escape_done = [False]
        last_icon_col = [None]

        def tick():
            if self._cancelled:
                try: win.destroy()
                except Exception: pass
                self._win = None
                self._done_evt.set()
                return

            elapsed = time.monotonic() - start_t
            remaining_f = max(0.0, self._total - elapsed)
            remaining_i = max(0, math.ceil(remaining_f))
            self._remaining = remaining_i

            col = _smooth_color(remaining_f, self._total)

            canvas.itemconfig(text_id, text=f"{lang.t('countdown_title')} - {remaining_i}s", fill=col)
            # NAPRAWA: ikonę przerysowywano 33 razy na sekundę (nowy
            # obrazek PIL + PhotoImage). Na słabszych maszynach powodowało
            # to widoczne przycinanie animacji i całego pulpitu. Kolor
            # zmienia się płynnie, więc wystarczy odświeżać ikonę dopiero,
            # gdy naprawdę się zmieni.
            if icon_id is not None and col != last_icon_col[0]:
                _ph = icons.photo("timer", 22, col, "bold")
                if _ph is not None:
                    last_icon_col[0] = col
                    canvas._icon_ref = _ph
                    canvas.itemconfig(icon_id, image=_ph)
            canvas.itemconfig(bg_id,   outline=col)
            if add_btn is not None:
                try:
                    add_btn.configure(fg=col, highlightbackground=col)
                except Exception:
                    pass

            ratio  = remaining_f / self._total
            bar_x2 = 20 + (W - 40) * ratio
            canvas.coords(bar_fg, 20, H-14, max(20, bar_x2), H-6)
            canvas.itemconfig(bar_fg, fill=col)

            if remaining_f <= 1.0 and not escape_done[0]:
                escape_done[0] = True
                if self._on_escape:
                    threading.Thread(target=self._on_escape, daemon=True).start()

            if remaining_f <= 0:
                try: win.destroy()
                except Exception: pass
                self._win = None
                self._done_evt.set()
                if self._on_done and not self._cancelled:
                    threading.Thread(target=self._on_done, daemon=True).start()
                return

            win.after(30, tick)

        win.after(300, tick)

def show_countdown_blocking(seconds: int, on_escape=None, on_add_minute=None) -> CountdownToast:

    toast = CountdownToast(seconds, on_escape=on_escape, on_add_minute=on_add_minute)
    toast.show_blocking()
    return toast
