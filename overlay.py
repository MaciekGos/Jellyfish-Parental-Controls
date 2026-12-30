
import tkinter as tk
import threading
import ctypes
import sys
import tk_manager
import icons
import popup_position

def _rounded_rect(canvas, x1, y1, x2, y2, r, **kwargs):
    points = [
        x1+r, y1, x2-r, y1, x2, y1, x2, y1+r,
        x2, y2-r, x2, y2, x2-r, y2, x1+r, y2,
        x1, y2, x1, y2-r, x1, y1+r, x1, y1,
    ]
    return canvas.create_polygon(points, smooth=True, **kwargs)

def _lerp_color(c1: tuple, c2: tuple, t: float) -> str:

    r = int(c1[0] + (c2[0] - c1[0]) * t)
    g = int(c1[1] + (c2[1] - c1[1]) * t)
    b = int(c1[2] + (c2[2] - c1[2]) * t)
    return f"#{r:02x}{g:02x}{b:02x}"

class ToastPopup:
    def __init__(self, message: str, color: str = "#f59e0b", duration: int = 6, icon: str = None):
        self.icon = icon
        self.message = message
        self.color = color
        self.duration = duration

    def show(self):
        tk_manager.schedule(self._create)

    def _create(self):
        root = tk_manager.get_root()
        win = tk.Toplevel(root)
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.attributes("-alpha", 0.0)
        tk_manager.keep_on_top(win)

        CHROMA = "#010101"
        win.configure(bg=CHROMA)
        win.attributes("-transparentcolor", CHROMA)

        sw = win.winfo_screenwidth()
        sh = win.winfo_screenheight()
        W = min(400, max(260, sw - 40))
        H = min(72, max(56, sh - 40))
        target_x, target_y = popup_position.get_popup_position(sw, sh, W, H)
        start_y  = sh + 10
        linux = sys.platform != "win32"

        win.geometry(f"{W}x{H}+{target_x}+{target_y if linux else start_y}")

        canvas = tk.Canvas(win, width=W, height=H, bg=CHROMA, highlightthickness=0)
        canvas.pack()
        _rounded_rect(canvas, 2, 2, W-2, H-2, 18,
                      fill="#0f172a", outline=self.color, width=2)

        canvas.create_rectangle(10, 10, 17, H-10, fill=self.color, outline="", tags="bar")
        _ph = icons.photo(self.icon, 28, self.color, "bold") if self.icon else None
        if _ph is not None:
            canvas._icon_ref = _ph
            canvas.create_image(40, H//2, image=_ph, anchor="center", tags="icon")
        canvas.create_text(W//2 + (30 if _ph is not None else 10), H//2, text=self.message,
                           fill="white", font=("Segoe UI", 12, "bold"),
                           anchor="center", tags="msg", width=W - 100)

        FRAMES   = 18
        duration_ms = self.duration * 1000
        moved = [False]
        fade_reset = [False]

        def on_drag_start():
            # Przeciaganie w trakcie animacji: konczymy wsuniecie w miejscu
            # upuszczenia i przywracamy pelna widocznosc.
            moved[0] = True
            fade_reset[0] = True
            try:
                win.attributes("-alpha", 0.95)
            except Exception:
                pass

        drag = popup_position.PopupDrag(win, [canvas], on_start=on_drag_start)

        def _destroy():
            try:
                win.destroy()
            except Exception:
                pass

        def fade_out(step=0):
            if drag.active:
                win.after(30, lambda: fade_out(step))
                return
            if fade_reset[0]:
                fade_reset[0] = False
                step = 0
            FADE_FRAMES = 20
            if step > FADE_FRAMES:
                _destroy()
                return
            alpha = 0.95 * (1 - step / FADE_FRAMES)
            try:
                win.attributes("-alpha", max(0.0, alpha))
                win.after(20, lambda: fade_out(step + 1))
            except Exception:
                _destroy()

        def expire():
            if drag.active:
                win.after(100, expire)
                return
            if linux:
                _destroy()
            else:
                fade_out()

        def slide_in(step=0):
            if moved[0]:
                # Uzytkownik przeciagnal okienko przed koncem animacji -
                # nie wracamy na stara pozycje, tylko odliczamy czas od nowa.
                win.after(duration_ms, expire)
                return
            if step > FRAMES:
                win.after(duration_ms, expire)
                return
            t = step / FRAMES
            ease = 1 - (1 - t) ** 3
            cur_y = int(start_y + (target_y - start_y) * ease)
            win.geometry(f"{W}x{H}+{target_x}+{cur_y}")
            win.attributes("-alpha", min(0.95, ease))
            win.after(16, lambda: slide_in(step + 1))

        if linux:
            win.after(duration_ms, expire)
        else:
            win.after(50, slide_in)

class BlockScreenOverlay:
    def __init__(self, config, timer):
        self.config = config
        self.timer = timer
        self._win = None

    def show(self):
        tk_manager.schedule(self._create)

    def _create(self):
        root = tk_manager.get_root()
        win = tk.Toplevel(root)
        self._win = win
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.attributes("-fullscreen", True)
        win.configure(bg="#0f0f1a")

        def keep_focus():
            if self._win:
                try:
                    self._win.attributes("-topmost", True)
                    self._win.lift()
                    self._win.focus_force()
                    self._win.after(500, keep_focus)
                except Exception:
                    pass
        win.after(500, keep_focus)

        sw = win.winfo_screenwidth()
        sh = win.winfo_screenheight()
        canvas = tk.Canvas(win, width=sw, height=sh, bg="#0f0f1a", highlightthickness=0)
        canvas.pack(fill="both", expand=True)

        canvas.create_text(sw//2, sh//2-160, text="Koniec czasu",
                           font=("Segoe UI", 40, "bold"), fill="#ef4444")
        canvas.create_text(sw//2, sh//2-100, text="Czas na komputerze minal",
                           font=("Segoe UI", 28, "bold"), fill="#f1f5f9")
        canvas.create_text(sw//2, sh//2-60, text="Dzisiejszy limit zostal wykorzystany.",
                           font=("Segoe UI", 14), fill="#94a3b8")
        canvas.create_line(sw//2-200, sh//2-20, sw//2+200, sh//2-20,
                           fill="#334155", width=1)

        btn_logout = tk.Button(win, text="Zablokuj ekran (Win+L)",
                               command=lambda: ctypes.windll.user32.LockWorkStation(),
                               bg="#1e293b", fg="#f1f5f9",
                               font=("Segoe UI", 13, "bold"), relief="flat",
                               padx=32, pady=14, cursor="hand2",
                               activebackground="#334155", activeforeground="white", bd=0)
        canvas.create_window(sw//2, sh//2+40, window=btn_logout, width=280, height=52)

        btn_parent = tk.Button(win, text="Jestem rodzicem - dodaj czas",
                               command=lambda: self._parent_login(win),
                               bg="#2563eb", fg="white",
                               font=("Segoe UI", 13, "bold"), relief="flat",
                               padx=32, pady=14, cursor="hand2",
                               activebackground="#1d4ed8", activeforeground="white", bd=0)
        canvas.create_window(sw//2, sh//2+110, window=btn_parent, width=320, height=52)

        canvas.create_text(sw//2, sh-40, text="KontrolaRodzicielska",
                           font=("Segoe UI", 10), fill="#334155")
        try:
            win.grab_set()
        except Exception:
            pass

    def close(self):
        def _do():
            if self._win:
                try:
                    self._win.grab_release()
                    self._win.destroy()
                except Exception:
                    pass
                self._win = None
        tk_manager.schedule(_do)

    def _parent_login(self, parent_win):
        sw = parent_win.winfo_screenwidth()
        sh = parent_win.winfo_screenheight()
        root = tk_manager.get_root()

        pin_win = tk.Toplevel(root)
        pin_win.overrideredirect(True)
        pin_win.attributes("-topmost", True)
        tk_manager.keep_on_top(pin_win)
        w, h = 360, 250
        pin_win.geometry(f"{w}x{h}+{(sw-w)//2}+{(sh-h)//2}")
        pin_win.configure(bg="#1e293b")

        tk.Label(pin_win, text="PIN Rodzica", bg="#1e293b", fg="#f1f5f9",
                 font=("Segoe UI", 16, "bold")).pack(pady=(24, 4))
        tk.Label(pin_win, text="Podaj PIN aby dodac czas:",
                 bg="#1e293b", fg="#94a3b8", font=("Segoe UI", 11)).pack(pady=(0, 12))

        pin_var = tk.StringVar()
        pin_entry = tk.Entry(pin_win, textvariable=pin_var, show="*",
                             font=("Segoe UI", 18), bg="#0f172a", fg="white",
                             insertbackground="white", relief="flat", justify="center", bd=8)
        pin_entry.pack(padx=32, fill="x")
        pin_entry.focus_set()

        msg_lbl = tk.Label(pin_win, text="", bg="#1e293b", fg="#ef4444",
                           font=("Segoe UI", 10))
        msg_lbl.pack(pady=6)

        def open_time_dialog():
            pin_win.destroy()
            mins_win = tk.Toplevel(root)
            mins_win.overrideredirect(True)
            mins_win.attributes("-topmost", True)
            tk_manager.keep_on_top(mins_win)
            mw, mh = 320, 200
            mins_win.geometry(f"{mw}x{mh}+{(sw-mw)//2}+{(sh-mh)//2}")
            mins_win.configure(bg="#1e293b")
            tk.Label(mins_win, text="Ile minut dodac?", bg="#1e293b", fg="#f1f5f9",
                     font=("Segoe UI", 14, "bold")).pack(pady=(20, 8))
            mins_var = tk.StringVar(value="30")
            mins_entry = tk.Entry(mins_win, textvariable=mins_var, font=("Segoe UI", 16),
                                  bg="#0f172a", fg="white", insertbackground="white",
                                  relief="flat", justify="center", bd=8)
            mins_entry.pack(padx=40, fill="x")
            mins_entry.focus_set()

            def confirm(event=None):
                try:
                    mins = int(mins_var.get())
                    if mins < 1: raise ValueError()
                    self.config.add_extra_minutes(mins)
                    self.timer.reset_warnings()
                    # NAPRAWA: wymuś natychmiastowy push zmiany czasu do bazy
                    # zamiast czekać na kolejny cykl synchronizacji w tle.
                    try:
                        import appwrite_client
                        appwrite_client.push_state_now(self.config)
                    except Exception:
                        pass
                    mins_win.destroy()
                    self.close()
                except Exception:
                    pass

            mins_entry.bind("<Return>", confirm)
            tk.Button(mins_win, text="Dodaj czas i odblokuj",
                      command=confirm, bg="#16a34a", fg="white",
                      font=("Segoe UI", 12, "bold"), relief="flat",
                      padx=16, pady=10, cursor="hand2").pack(pady=16)

        def check_pin(event=None):
            pin = pin_var.get()
            if not pin: return
            if self.config.verify_pin(pin):
                open_time_dialog()
            else:
                msg_lbl.config(text="Nieprawidlowy PIN")
                pin_var.set("")

        pin_entry.bind("<Return>", check_pin)
        tk.Button(pin_win, text="Potwierdz", command=check_pin,
                  bg="#2563eb", fg="white", font=("Segoe UI", 11, "bold"),
                  relief="flat", padx=16, pady=8, cursor="hand2").pack(pady=8)
        tk.Button(pin_win, text="Anuluj", command=pin_win.destroy,
                  bg="#334155", fg="#94a3b8", font=("Segoe UI", 10),
                  relief="flat", padx=12, pady=6, cursor="hand2").pack()

class OverlayManager:
    def __init__(self):
        self._config = None
        self._timer = None
        self._block_screen = None

    def set_deps(self, config, timer):
        self._config = config
        self._timer = timer

    def show_warning(self, message: str, color: str = "#f59e0b", duration: int = 6, icon: str = "warning"):
        ToastPopup(message, color, duration, icon).show()

    def show_end_screen(self, duration: int = 30):
        self.show_block_screen()

    def show_block_screen(self):
        bs = BlockScreenOverlay(self._config, self._timer)
        self._block_screen = bs
        bs.show()

    def show_request_notification(self, message: str, on_approve, on_deny):
        def _create():
            root = tk_manager.get_root()
            win = tk.Toplevel(root)
            win.overrideredirect(True)
            win.attributes("-topmost", True)
            win.attributes("-alpha", 0.95)
            tk_manager.keep_on_top(win)
            sw = win.winfo_screenwidth()
            sh = win.winfo_screenheight()
            w = min(420, max(260, sw - 40))
            h = min(110, max(80, sh - 40))
            x, y = popup_position.get_popup_position(sw, sh, w, h)
            win.geometry(f"{w}x{h}+{x}+{y}")
            CHROMA = "#010101"
            win.configure(bg=CHROMA)
            win.attributes("-transparentcolor", CHROMA)
            canvas = tk.Canvas(win, width=w, height=h, bg=CHROMA, highlightthickness=0)
            canvas.pack()
            popup_position.PopupDrag(win, [canvas])
            _rounded_rect(canvas, 2, 2, w-2, h-2, 18,
                          fill="#0f172a", outline="#3b82f6", width=2)
            canvas.create_text(w//2, 30, text=f"Prosby: {message}", fill="white",
                               font=("Segoe UI", 11, "bold"), anchor="center")

            def approve():
                win.destroy()
                threading.Thread(target=on_approve, daemon=True).start()

            def deny():
                win.destroy()
                threading.Thread(target=on_deny, daemon=True).start()

            canvas.create_window(w//2-70, 78,
                window=tk.Button(win, text="Zatwierdz", command=approve,
                    bg="#16a34a", fg="white", font=("Segoe UI", 10, "bold"), relief="flat"))
            canvas.create_window(w//2+70, 78,
                window=tk.Button(win, text="Odrzuc", command=deny,
                    bg="#dc2626", fg="white", font=("Segoe UI", 10, "bold"), relief="flat"))
            win.after(60000, lambda: (win.destroy(),
                                     threading.Thread(target=on_deny, daemon=True).start()))

        tk_manager.schedule(_create)
