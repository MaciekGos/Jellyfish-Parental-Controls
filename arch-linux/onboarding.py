
import tkinter as tk
from tkinter import font as tkfont
import window_dialog as messagebox
import threading, os, json, time
import tk_manager, lang, branding, paths, icons
import windows_accounts
import accounts_store
import appwrite_client
import appwrite_wizard
import onboarding_sync
import broker_client
import shared_settings
from theme import Theme
import scroll_utils
import debug_log

def _set_icon(win):
    branding.apply_window_icon(win)

def _logo_widget(parent, th, size=28):
    return branding.get_logo_widget(parent, th.BG, size)

def _rounded_rect(canvas, x1, y1, x2, y2, r, **kw):
    pts = [x1+r,y1, x2-r,y1, x2,y1, x2,y1+r,
           x2,y2-r, x2,y2, x2-r,y2, x1+r,y2,
           x1,y2, x1,y2-r, x1,y1+r, x1,y1]
    return canvas.create_polygon(pts, smooth=True, **kw)

def run_onboarding(config) -> dict:
    lang.set_lang("en")
    result = {
        "language":    "en",
        "project_url": "",
        "device_id":   "komputer_dziecka",
        "role":        "child",
        "display_name": "",
        "completed":   False,
    }
    done = threading.Event()

    def _create():
        th   = Theme()
        root = tk_manager.get_root()
        active_sync = {"cancel_event": None}
        active_sync["cancel"] = None
        active_wizard = {"instance": None}
        exit_dialog = {"window": None}
        merge_prompt = {"window": None}
        header_exit = {"label": None}
        step3_ui = {}

        # ------------------------------------------------------------------
        # SZKIELET KREATORA
        # Wczesniej kazdy krok robil clear() na calym oknie (razem z naglowkiem)
        # i zmienial geometrie okna (600 -> 700 -> 720 -> 760 px). Efekt: przy
        # kazdym przejsciu okno znikalo, zsuwalo sie i pojawialo od nowa, czyli
        # wlasnie "miganie" i skakanie interfejsu. Teraz okno ma JEDEN, staly
        # rozmiar, naglowek z postepem jest trwaly, a miedzy krokami wymieniana
        # jest wylacznie tresc w `win` (dolny kontener).
        # ------------------------------------------------------------------
        # Szerokość: karty kont, lista dzieci i pigułki ról muszą się mieścić
        # bez poziomego obcinania prawej krawędzi. 560 px było zbyt wąskie
        # (scrollbar zasłaniał znaczniki wyboru dziecka).
        try:
            screen_w = root.winfo_screenwidth()
        except Exception:
            screen_w = 1280
        W = min(860, max(620, screen_w - 160))
        PAD = 32

        try:
            screen_h = root.winfo_screenheight()
        except Exception:
            screen_h = 900
        WIN_H = max(640, min(780, screen_h - 120))

        app_win = tk.Toplevel(root)
        app_win.withdraw()          # pokazujemy dopiero gotowy 1. krok
        app_win.title("Jellyfish Parental Controls")
        app_win.resizable(False, False)
        app_win.configure(bg=th.BG)
        app_win.protocol("WM_DELETE_WINDOW", lambda: request_exit())
        _set_icon(app_win)
        try:
            px = max(0, (app_win.winfo_screenwidth() - W) // 2)
            py = max(0, (screen_h - WIN_H) // 3)
            app_win.geometry(f"{W}x{WIN_H}+{px}+{py}")
        except tk.TclError:
            pass

        # --- trwaly naglowek: marka, wyjscie, pasek postepu, kropki --------
        header = tk.Frame(app_win, bg=th.BG)
        header.pack(fill="x", padx=PAD, pady=(22, 0))

        brand = tk.Frame(header, bg=th.BG)
        brand.pack(fill="x")
        _logo_widget(brand, th, 22).pack(side="left", padx=(0, 8))
        tk.Label(brand, text="Jellyfish Parental Controls",
                 bg=th.BG, fg=th.TEXT,
                 font=("Segoe UI", 12, "bold")).pack(side="left")
        exit_lbl = tk.Label(brand, text=lang.t("onboarding_exit"),
                            bg=th.BG, fg=th.MUTED,
                            font=("Segoe UI", 9, "bold"), cursor="hand2")
        header_exit["label"] = exit_lbl
        exit_lbl.pack(side="right")
        exit_lbl.bind("<Button-1>", lambda _e: request_exit())
        exit_lbl.bind("<Enter>", lambda _e: exit_lbl.config(fg=th.RED))
        exit_lbl.bind("<Leave>", lambda _e: exit_lbl.config(fg=th.MUTED))

        progress_cv = tk.Canvas(header, height=4, bg=th.SEP,
                                highlightthickness=0, bd=0)
        progress_cv.pack(fill="x", pady=(14, 0))

        steps_row = tk.Frame(header, bg=th.BG)
        steps_row.pack(fill="x", pady=(10, 0))
        header_state = {"dots": [], "progress": progress_cv, "value": 0.0,
                        "total": 4}
        for _i in range(4):
            dot = tk.Canvas(steps_row, width=26, height=26, bg=th.BG,
                            highlightthickness=0)
            dot.pack(side="left", padx=(0, 8))
            header_state["dots"].append(dot)

        def _paint_progress():
            cv = header_state["progress"]
            cv.delete("all")
            try:
                width = cv.winfo_width()
            except tk.TclError:
                width = 0
            if width <= 1:
                return
            filled = max(0.0, min(1.0, header_state["value"])) * width
            if filled > 0:
                _rounded_rect(cv, 0, 0, filled, 4, 2,
                              fill=th.ACCENT, outline="")

        progress_cv.bind("<Configure>", lambda _e: _paint_progress())

        tk.Frame(header, bg=th.BORDER, height=1).pack(
            fill="x", pady=(12, 0))

        # --- kontener tresci kroku (to podmieniamy przy przejsciu) ---------
        body = tk.Frame(app_win, bg=th.BG)
        body.pack(fill="both", expand=True)
        win = body

        def set_step_height(height):
            """Zachowane dla zgodnosci z krokami. Okno ma teraz STALY
            rozmiar, wiec geometria nie jest juz zmieniana przy przejsciu
            (to bylo glowne zrodlo mrugania kreatora)."""
            return

        def clear():
            for w in win.winfo_children():
                w.destroy()

        def spacer(h=8):
            tk.Frame(win, bg=th.BG, height=h).pack()

        def rounded_card(parent, height, radius=14, pad_x=PAD, pad_y=16):
            outer = tk.Frame(parent, bg=th.BG)
            outer.pack(fill="x", padx=pad_x, pady=(0, 4))

            cw = W - pad_x * 2
            cv = tk.Canvas(outer, width=cw, height=height,
                           bg=th.BG, highlightthickness=0)
            cv.pack()

            fill   = th.CARD
            border = th.BORDER
            _rounded_rect(cv, 1, 1, cw - 1, height - 1, radius,
                          fill=fill, outline=border, width=1)

            inner = tk.Frame(cv, bg=fill, padx=pad_y, pady=pad_y)
            cv.create_window(cw//2, height//2, window=inner,
                             width=cw - 4, height=height - 4)
            return inner, cv

        def big_btn(parent, text_var_or_str, cmd, color=None, width=None, enabled=True):
            """Glowny przycisk kreatora.

            UX: staly rozmiar (54 px) na wszystkich krokach, zaokraglenie 14,
            wyrazny stan hover (ciemniejszy), stan wcisniecia (jeszcze
            ciemniejszy), kursor „lapka” i szary, nieklikalny wyglad po
            wylaczeniu - zamiast dotychczasowego skoku koloru bez informacji,
            ze przycisk jest nieaktywny.
            """
            c  = color or th.ACCENT
            disabled_c = th.DISABLED if getattr(th, "DISABLED", None) else th.SEP
            bw = (W - PAD*2) if width is None else width
            bh = 54
            state = {"enabled": enabled, "hover": False}

            cv = tk.Canvas(parent, width=bw, height=bh,
                           bg=th.BG, highlightthickness=0, bd=0,
                           cursor="hand2" if enabled else "arrow")
            cv.pack(padx=PAD, pady=(10, 0))

            rect_id = _rounded_rect(cv, 0, 0, bw, bh, 14,
                                    fill=(c if enabled else disabled_c),
                                    outline="")
            _pressed = _darken(_darken(c))

            fg = "white" if enabled else th.MUTED
            if isinstance(text_var_or_str, tk.StringVar):
                lbl = tk.Label(cv, textvariable=text_var_or_str,
                               bg=(c if enabled else disabled_c), fg=fg,
                               font=("Segoe UI", 12, "bold"),
                               cursor="hand2" if enabled else "arrow")
            else:
                lbl = tk.Label(cv, text=text_var_or_str,
                               bg=(c if enabled else disabled_c), fg=fg,
                               font=("Segoe UI", 12, "bold"),
                               cursor="hand2" if enabled else "arrow")

            cv.create_window(bw // 2, bh // 2, window=lbl)

            def _paint(fill):
                cv.itemconfig(rect_id, fill=fill)
                lbl.configure(bg=fill)

            def on_enter(_e):
                state["hover"] = True
                if state["enabled"]:
                    _paint(_darken(c))

            def on_leave(_e):
                state["hover"] = False
                if state["enabled"]:
                    _paint(c)

            def on_press(_e):
                if state["enabled"]:
                    _paint(_pressed)

            def on_release(_e):
                if not state["enabled"]:
                    return
                _paint(_darken(c) if state["hover"] else c)
                cmd()

            for w in (cv, lbl):
                w.bind("<Enter>", on_enter)
                w.bind("<Leave>", on_leave)
                w.bind("<ButtonPress-1>", on_press)
                w.bind("<ButtonRelease-1>", on_release)

            def set_enabled(en):
                state["enabled"] = en
                fill = c if en else disabled_c
                _paint(fill)
                cursor = "hand2" if en else "arrow"
                lbl.configure(fg=("white" if en else th.MUTED), cursor=cursor)
                try:
                    cv.configure(cursor=cursor)
                except tk.TclError:
                    pass

            cv._lbl = lbl
            cv.set_enabled = set_enabled
            return cv, lbl, set_enabled

        def enable_when_filled(entries, set_enabled_fn, extra_check=None):
            def check(*_):
                ok = all(e.get().strip() for e in entries)
                if ok and extra_check:
                    ok = extra_check()
                set_enabled_fn(ok)
            for e in entries:
                e.bind("<KeyRelease>", check)
            check()

        def ghost_btn(parent, text, cmd):
            """Dyskretny przycisk drugorzedny (np. „Pomin PIN”)."""
            b = tk.Label(parent, text=text, bg=th.BG, fg=th.MUTED,
                         font=("Segoe UI", 10), cursor="hand2",
                         padx=8, pady=6)
            b.bind("<Button-1>", lambda e: cmd())
            b.bind("<Enter>", lambda e: b.config(fg=th.ACCENT,
                                                 font=("Segoe UI", 10, "underline")))
            b.bind("<Leave>", lambda e: b.config(fg=th.MUTED,
                                                 font=("Segoe UI", 10)))
            return b

        def input_fld(parent, default="", show=""):
            e = tk.Entry(parent, bg=th.INPUT_BG, fg=th.INPUT_FG,
                         insertbackground=th.INPUT_FG,
                         font=("Segoe UI", 12), relief="flat", bd=0,
                         show=show, highlightthickness=1,
                         highlightbackground=th.BORDER,
                         highlightcolor=th.ACCENT)
            if default:
                e.insert(0, default)
            return e

        def pin_input(parent):
            vcmd = (win.register(lambda P: P == "" or (P.isdigit() and len(P) <= 4)), "%P")
            return tk.Entry(parent, bg=th.INPUT_BG, fg=th.INPUT_FG,
                            insertbackground=th.INPUT_FG,
                            font=("Segoe UI", 22), relief="flat", bd=0,
                            show="●", justify="center",
                            highlightthickness=1,
                            highlightbackground=th.BORDER,
                            highlightcolor=th.ACCENT,
                            validate="key", validatecommand=vcmd)

        def err_label(parent):
            lbl = tk.Label(parent, text="", bg=th.BG, fg=th.RED,
                           font=("Segoe UI", 9), wraplength=W - PAD*2,
                           justify="center")
            lbl.pack_forget()
            return lbl

        def _darken(hex_color):
            try:
                r = int(hex_color[1:3], 16)
                g = int(hex_color[3:5], 16)
                b = int(hex_color[5:7], 16)
                r = max(0, r - 25); g = max(0, g - 25); b = max(0, b - 25)
                return f"#{r:02x}{g:02x}{b:02x}"
            except Exception:
                return hex_color

        def request_exit():
            if exit_dialog["window"] is not None:
                exit_dialog["window"].lift()
                return

            dw, dh = 460, 300
            dialog = tk.Frame(app_win, bg=th.BG)
            exit_dialog["window"] = dialog
            dialog.place(x=0, y=0, relwidth=1, relheight=1)
            canvas = tk.Canvas(dialog, width=dw, height=dh, bg=th.BG,
                               highlightthickness=0, bd=0)
            canvas.place(relx=0.5, rely=0.5, anchor="center")
            _rounded_rect(canvas, 2, 2, dw - 2, dh - 2, 20,
                          fill=th.CARD, outline=th.BORDER, width=1)
            card = tk.Frame(canvas, bg=th.CARD)
            canvas.create_window(dw // 2, dh // 2, window=card,
                                 width=dw - 44, height=dh - 44)

            heading = tk.Frame(card, bg=th.CARD)
            heading.pack(fill="x", padx=16, pady=(16, 8))
            badge = tk.Canvas(heading, width=42, height=42, bg=th.CARD,
                              highlightthickness=0)
            badge.pack(side="left", padx=(0, 12))
            badge.create_oval(2, 2, 40, 40, fill=th.ACCENT_SOFT, outline="")
            badge.create_text(21, 21, text="!", fill=th.ORANGE,
                              font=("Segoe UI", 19, "bold"))
            tk.Label(heading, text=lang.t("onboarding_exit_title"),
                     bg=th.CARD, fg=th.TEXT,
                     font=("Segoe UI", 15, "bold")).pack(side="left")

            tk.Label(card, text=lang.t("onboarding_exit_body"),
                     bg=th.CARD, fg=th.TEXT2,
                     font=("Segoe UI", 10), wraplength=326,
                     justify="left").pack(anchor="w", padx=16, pady=(2, 14))

            buttons = tk.Frame(card, bg=th.CARD)
            buttons.pack(fill="x", padx=8, pady=(0, 8))

            def close_dialog():
                exit_dialog["window"] = None
                dialog.destroy()
                app_win.unbind("<Escape>")
                app_win.lift()
                app_win.focus_force()

            def action_button(text, color, callback, width):
                button = tk.Canvas(buttons, width=width, height=44, bg=th.CARD,
                                   highlightthickness=0, cursor="hand2")
                _rounded_rect(button, 1, 1, width - 1, 43, 12,
                              fill=color, outline="")
                label = tk.Label(button, text=text, bg=color, fg="white",
                                 font=("Segoe UI", 9, "bold"), cursor="hand2")
                button.create_window(width // 2, 22, window=label)
                button.bind("<Button-1>", lambda _e: callback())
                label.bind("<Button-1>", lambda _e: callback())
                button.pack(side="left", padx=4)

            def stay():
                close_dialog()

            def exit_anyway():
                event = active_sync["cancel_event"]
                cancel = active_sync["cancel"]
                if event is not None and cancel is not None:
                    cancel()
                wizard = active_wizard["instance"]
                if wizard is not None:
                    wizard.cancel()
                close_dialog()
                result["completed"] = False
                app_win.destroy()
                done.set()

            action_button(lang.t("onboarding_exit_stay"), th.ACCENT,
                          stay, 190)
            action_button(lang.t("onboarding_exit_confirm"), th.RED,
                          exit_anyway, 170)
            app_win.bind("<Escape>", lambda _e: stay())
            dialog.lift()

        def show_merge_prompt(names, on_confirm, on_cancel):
            unique_names = {}
            for name in names:
                clean_name = str(name).strip()
                if clean_name:
                    unique_names.setdefault(clean_name.lower(), clean_name)
            names = list(unique_names.values())
            if not names:
                on_confirm()
                return
            if merge_prompt["window"] is not None:
                merge_prompt["window"].lift()
                return

            dw = min(W - 24, 488)
            dh = min(max(360, app_win.winfo_height() - 24),
                     300 + min(6, len(names)) * 24)
            overlay = tk.Frame(app_win, bg=th.BG)
            merge_prompt["window"] = overlay
            overlay.place(x=0, y=0, relwidth=1, relheight=1)
            canvas = tk.Canvas(overlay, width=dw, height=dh, bg=th.BG,
                               highlightthickness=0, bd=0)
            canvas.place(relx=0.5, rely=0.5, anchor="center")
            _rounded_rect(canvas, 2, 2, dw - 2, dh - 2, 20,
                          fill=th.CARD, outline=th.BORDER, width=1)
            card = tk.Frame(canvas, bg=th.CARD)
            canvas.create_window(dw // 2, dh // 2, window=card,
                                 width=dw - 36, height=dh - 36)

            heading = tk.Frame(card, bg=th.CARD)
            heading.pack(fill="x", padx=12, pady=(12, 6))
            badge = tk.Canvas(heading, width=38, height=38, bg=th.CARD,
                              highlightthickness=0)
            badge.pack(side="left", padx=(0, 10))
            badge.create_oval(2, 2, 36, 36, fill=th.ACCENT_SOFT, outline="")
            badge.create_text(19, 19, text="!", fill=th.ORANGE,
                              font=("Segoe UI", 17, "bold"))
            tk.Label(
                heading, text=lang.t("merge_device_prompt_title"),
                bg=th.CARD, fg=th.TEXT,
                font=("Segoe UI", 13, "bold"), wraplength=dw - 100,
                justify="left").pack(side="left", fill="x", expand=True)

            tk.Label(
                card, text=lang.t("merge_device_prompt_body"),
                bg=th.CARD, fg=th.TEXT2, font=("Segoe UI", 9),
                wraplength=dw - 64, justify="left").pack(
                    anchor="w", padx=12, pady=(0, 8))
            tk.Label(
                card, text=lang.t("merge_device_names_label"),
                bg=th.CARD, fg=th.TEXT, font=("Segoe UI", 9, "bold"),
                wraplength=dw - 64, justify="left").pack(
                    anchor="w", padx=12, pady=(0, 4))

            names_frame = tk.Frame(
                card, bg=th.INPUT_BG, highlightthickness=1,
                highlightbackground=th.BORDER)
            names_frame.pack(fill="x", padx=12, pady=(0, 10))
            names_list = tk.Listbox(
                names_frame, height=min(6, len(names)), bd=0, relief="flat",
                bg=th.INPUT_BG, fg=th.TEXT, font=("Segoe UI", 9),
                activestyle="none", highlightthickness=0,
                selectbackground=th.INPUT_BG, selectforeground=th.TEXT)
            for name in names:
                names_list.insert("end", "• " + name)
            names_list.configure(state="disabled")
            names_list.pack(side="left", fill="both", expand=True,
                            padx=(8, 0), pady=4)
            if len(names) > 6:
                scrollbar = tk.Scrollbar(
                    names_frame, orient="vertical", command=names_list.yview,
                    bg=th.CARD, troughcolor=th.INPUT_BG)
                names_list.configure(yscrollcommand=scrollbar.set)
                scrollbar.pack(side="right", fill="y")

            buttons = tk.Frame(card, bg=th.CARD)
            buttons.pack(fill="x", padx=8, pady=(0, 8))

            def close_dialog(callback):
                try:
                    overlay.grab_release()
                except tk.TclError:
                    pass
                merge_prompt["window"] = None
                overlay.destroy()
                app_win.unbind("<Escape>", escape_binding)
                app_win.unbind("<Return>", return_binding)
                app_win.lift()
                callback()

            def action_button(text, color, callback, width):
                button = tk.Canvas(
                    buttons, width=width, height=42, bg=th.CARD,
                    highlightthickness=0, cursor="hand2")
                _rounded_rect(button, 1, 1, width - 1, 41, 11,
                              fill=color, outline="")
                label = tk.Label(
                    button, text=text, bg=color,
                    fg=("white" if color != th.INPUT_BG else th.TEXT),
                    font=("Segoe UI", 9, "bold"), cursor="hand2")
                button.create_window(width // 2, 21, window=label)
                button.bind(
                    "<Button-1>",
                    lambda _e: close_dialog(callback))
                label.bind(
                    "<Button-1>",
                    lambda _e: close_dialog(callback))
                button.pack(side="left", padx=4)
                return button

            action_button(lang.t("cancel"), th.INPUT_BG, on_cancel, 150)
            confirm_button = action_button(
                lang.t("confirm"), th.ACCENT, on_confirm, 190)
            escape_binding = app_win.bind(
                "<Escape>", lambda _e: close_dialog(on_cancel))
            return_binding = app_win.bind(
                "<Return>", lambda _e: close_dialog(on_confirm))
            overlay.lift()
            try:
                overlay.grab_set()
                confirm_button.focus_set()
            except tk.TclError:
                pass

        def draw_header(step_n, total=4):
            """Aktualizuje TRWALY naglowek zamiast budowac go od nowa.

            Wczesniej kazdy krok tworzyl wlasny naglowek, wiec cala gora okna
            znikala i powstawala na nowo przy kazdym przejsciu (widoczne
            mruganie). Teraz zmieniaja sie tylko kolory kropek i pasek
            postepu, a uklad pozostaje nietkniety.
            """
            header_state["total"] = total
            header_state["value"] = max(0.0, min(1.0, step_n / max(1, total)))

            dots = header_state["dots"]
            while len(dots) < total:
                dot = tk.Canvas(steps_row, width=26, height=26, bg=th.BG,
                                highlightthickness=0)
                dot.pack(side="left", padx=(0, 8))
                dots.append(dot)

            for idx, dot in enumerate(dots):
                i = idx + 1
                dot.delete("all")
                if i > total:
                    dot.pack_forget()
                    continue
                if i < step_n:
                    c, txt = th.GREEN, None
                elif i == step_n:
                    c, txt = th.ACCENT, str(i)
                else:
                    c, txt = th.SEP, str(i)
                dot.delete("all")
                dot.create_oval(1, 1, 25, 25, fill=c, outline="")
                if txt is None:
                    _chk = icons.photo("check", 14, "#ffffff", "bold")
                    dot._chk = _chk
                    dot.create_image(13, 13, image=_chk)
                else:
                    dot.create_text(13, 13, text=txt, fill="white",
                                    font=("Segoe UI", 9, "bold"))

            if header_exit["label"] is not None:
                header_exit["label"].config(text=lang.t("onboarding_exit"))
            _paint_progress()

        def step1():
            clear()
            set_step_height(600)
            draw_header(1)

            scroll_area = tk.Frame(win, bg=th.BG)
            scroll_area.pack(fill="both", expand=True)
            content_canvas = tk.Canvas(
                scroll_area, bg=th.BG, highlightthickness=0, bd=0)
            content_scroll = tk.Scrollbar(
                scroll_area, orient="vertical", command=content_canvas.yview,
                bg=th.BG, troughcolor=th.BG, activebackground=th.BORDER,
                highlightthickness=0, bd=0)
            content_canvas.configure(yscrollcommand=content_scroll.set)
            content_canvas.pack(side="left", fill="both", expand=True)
            content_scroll.place(
                relx=1.0, rely=0, relheight=1.0, anchor="ne", width=12)
            content = tk.Frame(content_canvas, bg=th.BG)
            content_id = content_canvas.create_window(
                (0, 0), window=content, anchor="nw", width=W)
            content.bind(
                "<Configure>",
                lambda _e: content_canvas.configure(
                    scrollregion=content_canvas.bbox("all")))
            content_canvas.bind(
                "<Configure>",
                lambda e: content_canvas.itemconfigure(
                    content_id, width=e.width))
            scroll_utils.bind_smooth_scroll(content_canvas, app_win)

            title_lbl = tk.Label(content, text=lang.t("lang_title"),
                                  bg=th.BG, fg=th.TEXT,
                                  font=("Segoe UI", 16, "bold"))
            title_lbl.pack(pady=(18, 2))

            sub_lbl = tk.Label(content,
                                text=lang.t("lang_welcome") + " Jellyfish PC",
                                bg=th.BG, fg=th.TEXT2,
                                font=("Segoe UI", 10))
            sub_lbl.pack(pady=(0, 14))

            var = tk.StringVar(value=result["language"])

            # Wybor jezyka jako kafelki (zamiast systemowych Radiobuttonow):
            # wiekszy obszar klikalny, wyrazne zaznaczenie kolorem i ikona
            # „check”, spojny wyglad z reszta kreatora.
            column_count = 2
            row_count = (len(lang.LANGUAGES) + column_count - 1) // column_count
            card_h = row_count * 56 + 12
            inner, _ = rounded_card(content, card_h, pad_y=6)

            cell_w = 224
            cell_h = 46
            refreshers = []

            def make_option(row, col, code, name):
                holder = tk.Frame(inner, bg=th.CARD)
                holder.grid(row=row, column=col, padx=4, pady=4, sticky="w")

                cv = tk.Canvas(holder, width=cell_w, height=cell_h,
                               bg=th.CARD, highlightthickness=0, bd=0,
                               cursor="hand2")
                cv.pack()
                rect = _rounded_rect(cv, 1, 1, cell_w - 1, cell_h - 1, 11,
                                     fill=th.CARD, outline=th.BORDER, width=1)
                lbl = tk.Label(cv, text=name, bg=th.CARD, fg=th.TEXT,
                               font=("Segoe UI", 11), cursor="hand2")
                cv.create_window(16, cell_h // 2, window=lbl, anchor="w")

                def refresh(hover=False, _code=code, _cv=cv, _rect=rect,
                            _lbl=lbl):
                    selected = (var.get() == _code)
                    if selected:
                        fill, border = th.ACCENT_SOFT, th.ACCENT
                        label_fg = th.ACCENT_SOFT_FG
                    else:
                        fill = th.CARD2 if hover else th.CARD
                        border, label_fg = th.BORDER, th.TEXT
                    _cv.itemconfig(_rect, fill=fill, outline=border,
                                   width=2 if selected else 1)
                    _lbl.configure(bg=fill, fg=label_fg)
                    _cv.delete("chk")
                    if selected:
                        mark = icons.photo("check", 13, th.ACCENT, "bold")
                        _cv._chk = mark
                        _cv.create_image(cell_w - 18, cell_h // 2,
                                         image=mark, tags="chk")

                def choose(_e=None, _code=code):
                    var.set(_code)

                for widget in (cv, lbl):
                    widget.bind("<Button-1>", choose)
                    widget.bind("<Enter>", lambda _e, r=refresh: r(True))
                    widget.bind("<Leave>", lambda _e, r=refresh: r(False))

                refreshers.append(refresh)
                refresh()

            for index, (code, name) in enumerate(lang.LANGUAGES.items()):
                make_option(index // column_count, index % column_count,
                            code, name)

            tk.Frame(content, bg=th.BG, height=14).pack()

            btn_var = tk.StringVar(value=lang.t("lang_btn"))
            btn_cv, btn_lbl, _btn_enable = big_btn(content, btn_var, lambda: go_step2())

            def on_lang(*_):
                c = var.get()
                result["language"] = c
                lang.set_lang(c)
                title_lbl.config(text=lang.t("lang_title"))
                sub_lbl.config(  text=lang.t("lang_welcome") + " Jellyfish PC")
                btn_var.set(lang.t("lang_btn"))
                if header_exit["label"] is not None:
                    header_exit["label"].config(text=lang.t("onboarding_exit"))

            var.trace_add("write", on_lang)
            var.trace_add("write", lambda *_: [r() for r in refreshers])

            def go_step2():
                result["language"] = var.get()
                lang.set_lang(var.get())
                step2()

        def step2():
            """Krok „Połączenie z Appwrite" - cały ekran to wspólny kreator
            (appwrite_wizard.py): jeden przycisk „Połącz z Appwrite” i
            jego kroki. Ten sam kreator otwiera się później z Panelu
            Rodzica (Urządzenia -> Zmień połączenie z Appwrite). Wynik
            zapisujemy dopiero na jego końcu."""
            clear()
            set_step_height(720)
            draw_header(2)
            host = tk.Frame(win, bg=th.BG)
            host.pack(fill="both", expand=True)

            def on_finish(res):
                try:
                    appwrite_wizard.commit_config(res)
                except Exception as e:
                    messagebox.showerror(lang.t("ok"), lang.t("sbw_err_broker") + f"\n({e})", parent=win)
                    return
                result["project_url"] = res["project_url"]
                step3(skip_db=False)

            def on_skip():
                result["project_url"] = ""
                step3(skip_db=True)

            # parent_win MUSI byc oknem (Toplevel): kreator Appwrite uzywa
            # parent_win.geometry() do dopasowania wysokosci po rozwineciu
            # formularza recznego. `host` (ramka w tresci) zostaje miejscem,
            # w ktorym kreator sie rysuje.
            active_wizard["instance"] = appwrite_wizard.AppwriteWizard(
                app_win, host, th, width=W, pad=PAD,
                on_finish=on_finish, on_skip=on_skip,
                min_height=420)
            active_wizard["instance"].start()

        def step3(skip_db=False):
            clear()
            set_step_height(760)
            draw_header(3)

            # Nagłówek z ikoną - spójny z resztą odnowionego ekranu.
            hero = tk.Frame(win, bg=th.BG)
            hero.pack(fill="x", padx=PAD, pady=(18, 12))
            hero_badge = tk.Frame(hero, bg=th.ACCENT_SOFT, padx=10, pady=10)
            hero_badge.pack(side="left", anchor="n")
            icons.label(hero_badge, "users-three", 22, th.ACCENT_SOFT_FG,
                        bg=th.ACCENT_SOFT).pack()
            hero_text = tk.Frame(hero, bg=th.BG)
            hero_text.pack(side="left", fill="x", expand=True, padx=(12, 0))
            tk.Label(hero_text, text=lang.t("onboarding_accounts_title"),
                     bg=th.BG, fg=th.TEXT, anchor="w",
                     font=("Segoe UI", 16, "bold")).pack(fill="x")
            tk.Label(hero_text, text=lang.t("onboarding_accounts_sub"),
                     bg=th.BG, fg=th.TEXT2, anchor="w",
                     wraplength=W - PAD*2 - 80, justify="left",
                     font=("Segoe UI", 9)).pack(fill="x", pady=(2, 0))

            # Pasek stanu bazy: od razu widać, czy wybór dziecka z listy
            # dotyczy prawdziwej bazy, czy tylko zapisu lokalnego.
            db_bar = tk.Frame(win, bg=th.CARD2, highlightthickness=1,
                              highlightbackground=th.BORDER, padx=10, pady=7)
            db_bar.pack(fill="x", padx=PAD, pady=(0, 8))
            db_text = tk.Label(db_bar, text="", bg=th.CARD2, fg=th.TEXT2,
                               font=("Segoe UI", 8, "bold"), anchor="w",
                               justify="left", wraplength=W - PAD*2 - 46)
            db_text.pack(side="left", fill="x", expand=True)

            logout_note = tk.Frame(
                win, bg=th.ACCENT_SOFT, highlightthickness=1,
                highlightbackground=th.BORDER, padx=10, pady=8)
            tk.Label(
                logout_note, text=lang.t("appwrite_child_logout_note"),
                bg=th.ACCENT_SOFT, fg=th.TEXT,
                font=("Segoe UI", 8, "bold"),
                wraplength=W - PAD*2 - 24, justify="left").pack(anchor="w")

            try:
                users = windows_accounts.list_local_users()
                list_error = None
            except Exception as e:
                import debug_log
                debug_log.log("onboarding_step3:list_local_users", e)
                users = []
                list_error = str(e)
            current_sid = windows_accounts.get_current_sid()

            # --- scrollowalna lista kont Windows -----------------------------
            scroll_outer = tk.Frame(win, bg=th.BG)
            scroll_outer.pack(fill="both", expand=True, padx=PAD)

            sc = tk.Canvas(scroll_outer, bg=th.BG, highlightthickness=0)
            sb = tk.Scrollbar(scroll_outer, orient="vertical", command=sc.yview)
            sc.configure(yscrollcommand=sb.set)
            sb.pack(side="right", fill="y")
            sc.pack(side="left", fill="both", expand=True)

            rows_wrap = tk.Frame(sc, bg=th.BG)
            rows_win = sc.create_window((0, 0), window=rows_wrap, anchor="nw")
            scroll_utils.fit_scrollregion(sc, rows_wrap, rows_win)

            # Płynny scroll kółkiem myszy, działający wszędzie w tym oknie
            # (nad dowolnym wierszem konta), nie tylko nad samym paskiem -
            # patrz scroll_utils.py.
            scroll_utils.bind_smooth_scroll(sc, app_win)

            row_state = {}
            # cid -> nazwa: dzieci już istniejące (Appwrite lub lokalne konta),
            # do których można dopisać to urządzenie zamiast tworzyć nowe.
            existing_children = {}

            def update_db_note():
                connected = bool(result.get("project_url")) and not skip_db
                if connected:
                    msg = lang.t("onb_db_connected")
                    if existing_children:
                        msg += " · " + lang.t("onb_db_children",
                                              n=str(len(existing_children)))
                    icons.set_text(db_text, "check-circle", msg, 13,
                                   th.GREEN, "bold")
                else:
                    icons.set_text(db_text, "database", lang.t("onb_db_local"),
                                   13, th.MUTED, "bold")

            def update_child_logout_note():
                show_note = (
                    bool(result.get("project_url")) and not skip_db
                    and any(st["role_var"].get() == "child"
                            for st in row_state.values()))
                if show_note and not logout_note.winfo_manager():
                    logout_note.pack(
                        fill="x", padx=PAD, pady=(0, 8), before=scroll_outer)
                elif not show_note and logout_note.winfo_manager():
                    logout_note.pack_forget()

            e_lbl = err_label(win)
            e_lbl.pack(pady=(6, 0))
            spinner = tk.Label(win, text="", bg=th.BG, fg=th.MUTED, font=("Segoe UI", 9))
            spinner.pack()

            sync_controls = tk.Frame(win, bg=th.BG)
            cancel_sync_lbl = tk.Label(
                sync_controls, text=lang.t("onboarding_sync_cancel"),
                bg=th.INPUT_BG, fg=th.TEXT, font=("Segoe UI", 9, "bold"),
                cursor="hand2", padx=12, pady=6)
            cancel_sync_lbl.bind("<Button-1>", lambda _e: cancel_accounts_check())
            retry_sync_lbl = tk.Label(
                sync_controls, text=lang.t("retry"),
                bg=th.ACCENT, fg="white", font=("Segoe UI", 9, "bold"),
                cursor="hand2", padx=12, pady=6)
            retry_sync_lbl.bind("<Button-1>", lambda _e: do_finish())

            spacer(4)
            _cv3, _lbl3, _finish_enable = big_btn(win, lang.t("confirm"), lambda: do_finish())

            if list_error:
                err_wrap = tk.Frame(rows_wrap, bg=th.BG)
                err_wrap.pack(fill="x", pady=20)
                icons.text_label(err_wrap, "warning", lang.t("accounts_list_failed"),
                         size=16, fg=th.RED, weight="bold",
                         bg=th.BG, font=("Segoe UI", 9, "bold"),
                         wraplength=W - PAD*2 - 20, justify="left").pack(anchor="w")
                tk.Label(err_wrap, text=list_error, bg=th.BG, fg=th.MUTED,
                         font=("Segoe UI", 7), wraplength=W - PAD*2 - 20,
                         justify="left").pack(anchor="w", pady=(4, 8))
                retry_lbl = tk.Label(err_wrap, text=lang.t("retry"),
                                     bg=th.INPUT_BG, fg=th.TEXT,
                                     font=("Segoe UI", 9, "bold"),
                                     cursor="hand2", padx=14, pady=6)
                retry_lbl.pack(anchor="w")
                retry_lbl.bind("<Button-1>", lambda e: step3(skip_db=skip_db))
            elif not users:
                tk.Label(rows_wrap, text=lang.t("no_accounts_found"),
                         bg=th.BG, fg=th.MUTED, font=("Segoe UI", 9),
                         wraplength=W - PAD*2 - 20, justify="left").pack(
                             anchor="w", pady=20)

            assignment_widgets = []
            step3_ui.update({
                "error_label": e_lbl,
                "spinner": spinner,
                "sync_controls": sync_controls,
                "cancel_sync_label": cancel_sync_lbl,
                "retry_sync_label": retry_sync_lbl,
                "finish_enable": _finish_enable,
                "assignment_widgets": assignment_widgets,
            })

            def simple_card(parent):
                """Karta konta: cienki pasek koloru roli + wewnętrzny padding."""
                f = tk.Frame(parent, bg=th.CARD, highlightthickness=1,
                            highlightbackground=th.BORDER)
                stripe = tk.Frame(f, width=4, bg=th.BORDER)
                stripe.pack(side="left", fill="y")
                inner = tk.Frame(f, bg=th.CARD, padx=16, pady=14)
                inner.pack(side="left", fill="both", expand=True)
                f.stripe = stripe
                f.inner = inner
                return f

            def build_row(u):
                sid = u["sid"]
                username = u["username"]

                row = simple_card(rows_wrap)
                row.pack(fill="x", pady=6)
                inner = row.inner

                head = tk.Frame(inner, bg=th.CARD)
                head.pack(fill="x")

                avatar = tk.Frame(head, bg=th.ACCENT_SOFT, padx=9, pady=8)
                avatar.pack(side="left")
                icons.label(avatar, "user", 18, th.ACCENT_SOFT_FG,
                            bg=th.ACCENT_SOFT).pack()

                title_wrap = tk.Frame(head, bg=th.CARD)
                title_wrap.pack(side="left", padx=(12, 0))
                tk.Label(title_wrap, text=username, bg=th.CARD, fg=th.TEXT,
                         font=("Segoe UI", 11, "bold"),
                         anchor="w").pack(anchor="w")
                tk.Label(title_wrap, text=sid, bg=th.CARD, fg=th.MUTED,
                         font=("Segoe UI", 7), anchor="w").pack(anchor="w")

                badges = tk.Frame(head, bg=th.CARD)
                badges.pack(side="right")
                if sid == current_sid:
                    tk.Label(badges, text=lang.t("this_is_you"), bg=th.ACCENT,
                             fg="white", font=("Segoe UI", 8, "bold"),
                             padx=8, pady=3).pack(side="right")

                admin_lbl = icons.text_label(badges, "shield-check",
                                     lang.t("is_admin_badge"),
                                     size=13, fg=th.RED, weight="bold",
                                     bg=th.CARD, font=("Segoe UI", 8, "bold"))
                if u["is_admin"]:
                    admin_lbl.pack(side="right", padx=(0, 8))

                # Ostrzeżenie zamiast blokady: konto administratora można
                # świadomie ustawić jako dziecko po zaznaczeniu checkboxa.
                admin_ack = {"value": False}

                warn_wrap = tk.Frame(inner, bg=th.CARD)

                def build_admin_warning():
                    for w in warn_wrap.winfo_children():
                        w.destroy()
                    tk.Label(warn_wrap, text=lang.t("child_cannot_be_admin"),
                             bg=th.CARD, fg=th.RED, font=("Segoe UI", 8),
                             wraplength=W - PAD*2 - 40, justify="left").pack(
                                 anchor="w", pady=(6, 4))

                    ack_var = tk.BooleanVar(value=admin_ack["value"])

                    def on_admin_ack():
                        admin_ack["value"] = bool(ack_var.get())
                        refresh_device_field()

                    tk.Checkbutton(warn_wrap, text=lang.t("child_is_admin_ack"),
                                   variable=ack_var, command=on_admin_ack,
                                   bg=th.CARD, fg=th.TEXT, selectcolor=th.CARD2,
                                   activebackground=th.CARD,
                                   activeforeground=th.TEXT,
                                   font=("Segoe UI", 8), anchor="w",
                                   wraplength=W - PAD*2 - 60,
                                   justify="left").pack(anchor="w", pady=(0, 2))

                    def do_remove_admin():
                        ok, msg = windows_accounts.remove_admin_rights(username)
                        if ok:
                            u["is_admin"] = False
                            admin_lbl.pack_forget()
                            warn_wrap.pack_forget()
                            refresh_device_field()
                        else:
                            icons.set_text(remove_err, "x-circle", msg, 14, th.RED, "bold")

                    rm_btn = tk.Label(warn_wrap,
                                      text=lang.t("btn_remove_admin"),
                                      bg=th.RED, fg="white",
                                      font=("Segoe UI", 8, "bold"),
                                      cursor="hand2", padx=10, pady=5)
                    rm_btn.bind("<Button-1>", lambda e: do_remove_admin())
                    rm_btn.pack(anchor="w")

                remove_err = tk.Label(warn_wrap, text="", bg=th.CARD, fg=th.RED,
                                      font=("Segoe UI", 8))
                remove_err.pack(anchor="w")

                # Odnowiona logika: ekran NIE resetuje już konfiguracji.
                # Jeżeli konto ma zapisaną rolę (accounts_store), pokazujemy
                # ją ponownie razem z nazwą urządzenia i wybranym dzieckiem.
                # Nowe konto: bieżący administrator = rodzic, pozostali =
                # „pomiń” (nikt nie zostaje dzieckiem przez pomyłkę).
                existing = accounts_store.get_account(sid) or {}
                saved_role = existing.get("role") or ""
                if saved_role == "skipped":
                    saved_role = "skip"
                if saved_role not in ("parent", "child", "skip"):
                    saved_role = ("parent" if (sid == current_sid and u["is_admin"])
                                  else "skip")
                initial_device = existing.get("device_id") or username
                role_var = tk.StringVar(value=saved_role)

                # Segmented control roli - trzy pigułki z ikonami.
                tk.Label(inner, text=lang.t("onb_role_label"), bg=th.CARD,
                         fg=th.MUTED, font=("Segoe UI", 8, "bold")).pack(
                             anchor="w", pady=(14, 4))
                btns_f = tk.Frame(inner, bg=th.CARD2, padx=4, pady=4)
                btns_f.pack(fill="x")
                btns_f.columnconfigure((0, 1, 2), weight=1)

                device_wrap = tk.Frame(inner, bg=th.CARD2, highlightthickness=1,
                                       highlightbackground=th.BORDER,
                                       padx=12, pady=10)
                device_e = {"widget": None}
                # Wybór: nowe dziecko czy dołączenie urządzenia do istniejącego.
                child_sel = {"var": tk.StringVar(value="")}
                # UWAGA: device_err musi być dzieckiem `row`, NIE
                # `device_wrap` - refresh_device_field() niszczy wszystkie
                # dzieci device_wrap przy każdej zmianie roli, a device_err
                # jest długożyjącym widgetem, do którego odwołują się
                # domknięcia select()/do_finish(). Gdy był dzieckiem
                # device_wrap, ginął po pierwszej zmianie roli i każde
                # kolejne odwołanie do niego wywalało TclError "invalid
                # command name" (co objawiało się jako "Zatwierdź nic nie
                # robi" - całe do_finish() padało po cichu w callbacku).
                device_err = tk.Label(inner, text="", bg=th.CARD, fg=th.RED,
                                      font=("Segoe UI", 8), anchor="w")

                def refresh_device_field():
                    for w in device_wrap.winfo_children():
                        w.destroy()
                    device_e["widget"] = None
                    # Usuń z listy widgety zniszczone przy poprzednim
                    # odświeżeniu, żeby blokowanie w trakcie synchronizacji
                    # nie próbowało ruszać nieistniejących już kontrolek.
                    assignment_widgets[:] = [
                        (w, h) for (w, h) in assignment_widgets
                        if w.winfo_exists()]
                    role = role_var.get()

                    if (role == "child" and u["is_admin"]
                            and not admin_ack["value"]):
                        build_admin_warning()
                        warn_wrap.pack(fill="x")
                        device_wrap.pack_forget()
                        device_err.pack_forget()
                        return
                    else:
                        warn_wrap.pack_forget()

                    if role == "child":
                        # Mega prosty wybór: konto Windows to urządzenie, więc
                        # nie trzeba nic wpisywać - wystarczy kliknąć dziecko
                        # z bazy. Nazwę podajemy WYŁĄCZNIE przy tworzeniu
                        # nowego dziecka.
                        kids = sorted(existing_children.items(),
                                      key=lambda kv: (str(kv[1]).casefold(),
                                                      str(kv[0])))
                        valid = {""} | {cid for cid, _n in kids}
                        current = child_sel["var"].get()
                        if current not in valid:
                            # Domyślnie zaznaczamy TYLKO dziecko o nazwie
                            # równej nazwie konta Windows. Wcześniej brane było
                            # zapisane wcześniej child_id, więc po każdej
                            # próbie „samo” zaznaczało się ostatnie dziecko
                            # z listy i wyglądało to jak zablokowany wybór.
                            current = ""
                            for cid, name in kids:
                                if (str(name).strip().casefold()
                                        == username.casefold()):
                                    current = cid
                                    break
                            child_sel["var"].set(current)

                        def _pick(cid):
                            child_sel["var"].set(cid)
                            # after_idle: nie niszczymy klikniętego wiersza w
                            # trakcie jego własnego callbacku.
                            win.after_idle(refresh_device_field)

                        if kids:
                            tk.Label(device_wrap, text=lang.t("onb_child_pick"),
                                     bg=th.CARD2, fg=th.MUTED,
                                     font=("Segoe UI", 8, "bold")).pack(
                                         anchor="w", pady=(0, 6))
                            pick_list = tk.Frame(device_wrap, bg=th.CARD2)
                            pick_list.pack(fill="x")

                            def _kid_row(cid, label, sub, icon_name):
                                sel = (child_sel["var"].get() == cid)
                                bg = th.ACCENT_SOFT if sel else th.CARD
                                r = tk.Frame(pick_list, bg=bg,
                                             highlightthickness=1,
                                             highlightbackground=(th.ACCENT if sel
                                                                  else th.BORDER),
                                             cursor="hand2")
                                r.pack(fill="x", pady=3)
                                ic = icons.label(r, icon_name, 15,
                                                 th.ACCENT_SOFT_FG if sel else th.MUTED,
                                                 bg=bg)
                                ic.pack(side="left", padx=(10, 0), pady=9)
                                txt = tk.Frame(r, bg=bg)
                                txt.pack(side="left", fill="x", expand=True,
                                         padx=(8, 4), pady=6)
                                tk.Label(txt, text=label, bg=bg, fg=th.TEXT,
                                         anchor="w", font=("Segoe UI", 9, "bold")).pack(fill="x")
                                tk.Label(txt, text=sub, bg=bg,
                                         fg=(th.ACCENT_SOFT_FG if sel else th.MUTED),
                                         anchor="w", font=("Segoe UI", 7)).pack(fill="x")
                                state_ic = icons.label(
                                    r, "check-circle" if sel else "circle", 15,
                                    th.ACCENT if sel else th.BORDER, bg=bg)
                                state_ic.pack(side="right", padx=(0, 10))

                                # Klikalny jest CAŁY wiersz, razem z etykietami
                                # nazwy i podpisu. Wcześniej wiązane były tylko
                                # ramki/ikony, a etykiety pokrywają większość
                                # wiersza - kliknięcie w nazwę dziecka nie
                                # robiło nic, więc wyboru nie dało się zmienić.
                                handler = lambda _e=None, c=cid: _pick(c)

                                def _bind_tree(widget, cid=cid, h=handler):
                                    try:
                                        widget.configure(cursor="hand2")
                                    except tk.TclError:
                                        pass
                                    widget.bind("<Button-1>", h)
                                    bound = [widget]
                                    for ch in widget.winfo_children():
                                        bound.extend(_bind_tree(ch, cid, h))
                                    return bound

                                for w in _bind_tree(r):
                                    assignment_widgets.append((w, handler))

                            for cid, name in kids:
                                _kid_row(cid, str(name),
                                         lang.t("onb_child_device_hint",
                                                device=initial_device),
                                         "baby")
                            _kid_row("", lang.t("onb_child_new"),
                                     lang.t("onb_child_new_hint"), "plus")
                        else:
                            child_sel["var"].set("")

                        if child_sel["var"].get() == "":
                            tk.Label(device_wrap,
                                     text=(lang.t("onb_new_child_name") if kids
                                           else lang.t("device_name_field")),
                                     bg=th.CARD2, fg=th.MUTED,
                                     font=("Segoe UI", 8, "bold")).pack(
                                         anchor="w", pady=(10 if kids else 0, 4))
                            entry_wrap = tk.Frame(device_wrap, bg=th.INPUT_BG,
                                                  highlightthickness=1,
                                                  highlightbackground=th.BORDER,
                                                  highlightcolor=th.ACCENT)
                            entry_wrap.pack(fill="x")
                            e = tk.Entry(entry_wrap, bg=th.INPUT_BG, fg=th.INPUT_FG,
                                        insertbackground=th.INPUT_FG,
                                        font=("Segoe UI", 10), relief="flat", bd=0,
                                        highlightthickness=0)
                            _prev = initial_device
                            if device_e["widget"] is not None:
                                try:
                                    _prev = (device_e["widget"].get().strip()
                                             or _prev)
                                except tk.TclError:
                                    pass
                            e.insert(0, _prev)
                            e.pack(fill="x", ipady=7, padx=8)
                            device_e["widget"] = e
                            assignment_widgets.append((e, None))
                        else:
                            # Istniejące dziecko: urządzeniem jest to konto
                            # Windows - nic nie wpisujemy, pole zostaje
                            # ukryte, ale niesie wartość dla zapisu.
                            e = tk.Entry(device_wrap)
                            e.insert(0, initial_device)
                            device_e["widget"] = e
                            tk.Label(device_wrap,
                                     text=lang.t("onb_child_device_auto",
                                                 device=initial_device),
                                     bg=th.CARD2, fg=th.MUTED,
                                     font=("Segoe UI", 8)).pack(
                                         anchor="w", pady=(6, 0))

                        device_wrap.pack(fill="x", pady=(10, 0))
                        device_err.pack(anchor="w", pady=(4, 0))
                    else:
                        device_wrap.pack_forget()
                        device_err.pack_forget()

                def _role_color(role):
                    return {"parent": th.ACCENT, "child": th.PURPLE,
                            "skip": th.BORDER}.get(role, th.BORDER)

                pill_draws = []

                def make_pill(col, value, text, icon_name):
                    holder = tk.Frame(btns_f, bg=th.CARD2)
                    holder.grid(row=0, column=col, sticky="ew", padx=3)
                    cv = tk.Canvas(holder, height=34, bg=th.CARD2,
                                   highlightthickness=0, bd=0,
                                   cursor="hand2")
                    cv.pack(fill="x")
                    hover = {"v": False}

                    def draw(_e=None):
                        w = max(cv.winfo_width(), 40)
                        sel = role_var.get() == value
                        fill = (th.ACCENT if sel else
                                (th.BG2 if hover["v"] else th.CARD))
                        edge = th.ACCENT if sel else th.BORDER
                        fg = "white" if sel else th.TEXT2
                        cv.delete("all")
                        _rounded_rect(cv, 1, 1, w - 1, 33, 9, fill=fill,
                                      outline=edge, width=1)
                        ph = icons.photo(icon_name, 14, fg, "bold")
                        if ph is not None:
                            cv._icon = ph
                            cv.create_image(13, 17, image=ph, anchor="w")
                        cv.create_text(w / 2 + 8, 17, text=text, fill=fg,
                                       font=("Segoe UI", 9, "bold"))

                    def select():
                        role_var.set(value)
                        for d in pill_draws:
                            d()
                        row.stripe.configure(bg=_role_color(value))
                        device_err.config(text="")
                        refresh_device_field()
                        update_child_logout_note()

                    select_handler = lambda _e: select()
                    cv.bind("<Button-1>", select_handler)
                    cv.bind("<Configure>", draw)
                    cv.bind("<Enter>",
                            lambda _e: (hover.__setitem__("v", True), draw()))
                    cv.bind("<Leave>",
                            lambda _e: (hover.__setitem__("v", False), draw()))
                    assignment_widgets.append((cv, select_handler))
                    pill_draws.append(draw)
                    return cv

                pills = {}
                pills["parent"] = make_pill(0, "parent",
                                            lang.t("role_parent"),
                                            "shield-check")
                pills["child"] = make_pill(1, "child",
                                           lang.t("role_child"), "baby")
                pills["skip"] = make_pill(2, "skip",
                                          lang.t("skip_account"), "x-circle")

                row.stripe.configure(bg=_role_color(role_var.get()))
                for _d in pill_draws:
                    _d()

                refresh_device_field()

                row_state[sid] = {
                    "username": username, "role_var": role_var,
                    "device_e": device_e, "device_err": device_err,
                    "child_sel": child_sel,
                    "refresh": refresh_device_field,
                    "user": u, "admin_ack": admin_ack,
                }

            row_build_errors = []
            for u in users:
                try:
                    build_row(u)
                except Exception as e:
                    import debug_log
                    debug_log.log("onboarding_step3:build_row", e,
                                   detail=f"user={u.get('username')!r}")
                    row_build_errors.append(u.get("username", "?"))

            update_child_logout_note()
            update_db_note()

            def _load_existing_children():
                """Lista dzieci do „dołącz do istniejącego” (bez blokowania UI)."""
                found = {}
                try:
                    if appwrite_client.is_configured():
                        ok, remote = appwrite_client.list_children()
                        if ok and remote:
                            for cid, data in remote.items():
                                if (data or {}).get("role") == "parent":
                                    continue
                                found[cid] = (data or {}).get("display_name") or cid
                except Exception:
                    found = {}
                if not found:
                    try:
                        for c in accounts_store.list_children():
                            if c.get("role") != "child" or not c.get("device_id"):
                                continue
                            cid = c.get("child_id") or c["device_id"]
                            found[cid] = c.get("display_name") or cid
                    except Exception:
                        pass

                def apply():
                    existing_children.clear()
                    existing_children.update(found)
                    update_db_note()
                    for st in row_state.values():
                        try:
                            st["refresh"]()
                        except tk.TclError:
                            pass

                try:
                    win.after(0, apply)
                except tk.TclError:
                    pass

            threading.Thread(target=_load_existing_children, daemon=True,
                             name="OnboardingExistingChildren").start()

            if row_build_errors:
                icons.text_label(rows_wrap, "warning",
                         lang.t("accounts_row_failed",
                                names=", ".join(row_build_errors)),
                         size=14, fg=th.RED,
                         bg=th.BG, font=("Segoe UI", 8),
                         wraplength=W - PAD*2 - 20, justify="left").pack(
                             anchor="w", pady=(6, 0))

            def do_finish():
                try:
                    assignments = []
                    seen_names = {}
                    local_duplicates = {}
                    merge_confirmed = set(
                        active_sync.get("merge_confirmed", set()))
                    for sid, st in row_state.items():
                        role = st["role_var"].get()
                        if role == "skip":
                            assignments.append((sid, "skipped", st["username"], "", ""))
                            continue
                        if role == "child":
                            if (st["user"]["is_admin"]
                                    and not st.get("admin_ack", {}).get("value")):
                                e_lbl.config(text=lang.t(
                                    "err_child_is_admin", u=st["username"]))
                                return
                            w = st["device_e"]["widget"]
                            did = w.get().strip() if w else ""
                            if not did:
                                st["device_err"].config(
                                    text=lang.t("err_device_empty"))
                                return
                            key = did.lower()
                            existing_id = (seen_names.get(key) or
                                           accounts_store.matching_device_id(
                                               did, exclude_sid=sid))
                            if existing_id:
                                key = existing_id.lower()
                                local_duplicates.setdefault(key, existing_id)
                                did = existing_id
                            seen_names[key] = did
                            st["device_err"].config(text="")
                            sel = st.get("child_sel") or {}
                            cid = (sel["var"].get() if sel.get("var") else "") or ""
                            # Puste child_id = nowe dziecko dla tego urządzenia.
                            assignments.append(
                                (sid, "child", st["username"], did, cid))
                        else:
                            assignments.append(
                                (sid, "parent", st["username"], "", ""))

                    e_lbl.config(text="")
                    db_project_url = result.get("project_url", "").strip()
                    if db_project_url and not skip_db:
                        _begin_accounts_check(
                            assignments, db_project_url, merge_confirmed,
                            local_duplicates.values())
                    elif local_duplicates:
                        names = [
                            name for key, name in local_duplicates.items()
                            if key not in merge_confirmed
                        ]
                        if names:
                            show_merge_prompt(
                                names,
                                lambda: _save_confirmed_local_merges(
                                    assignments, db_project_url,
                                    merge_confirmed, names, spinner),
                                _merge_prompt_declined)
                        else:
                            _save_accounts(assignments, db_project_url, spinner)
                    else:
                        _save_accounts(assignments, db_project_url, spinner)
                except Exception as ex:
                    import debug_log
                    debug_log.log("onboarding_step3:confirm", ex)
                    e_lbl.config(text=lang.t(
                        "accounts_save_failed", error=str(ex)[:120]))
                    _finish_enable(True)

        def _save_confirmed_local_merges(assignments, db_project_url,
                                         merge_confirmed, names, spinner):
            merge_confirmed.update(name.strip().lower() for name in names)
            active_sync["merge_confirmed"] = merge_confirmed
            _save_accounts(assignments, db_project_url, spinner)

        def _merge_prompt_declined():
            step3_ui["error_label"].config(text=lang.t("merge_device_declined"))
            icons.clear(step3_ui["spinner"])
            step3_ui["spinner"].config(text="")
            step3_ui["finish_enable"](True)

        def _begin_accounts_check(assignments, db_project_url,
                                  merge_confirmed=None, local_duplicates=None):
            cancel_event = threading.Event()
            active_sync["cancel_event"] = cancel_event
            active_sync["assignments"] = assignments
            active_sync["project_url"] = db_project_url
            active_sync["merge_confirmed"] = set(merge_confirmed or ())
            active_sync["local_duplicates"] = list(local_duplicates or ())
            step3_ui["finish_enable"](False)
            _set_assignment_widgets_enabled(False)
            step3_ui["error_label"].config(text="")
            step3_ui["retry_sync_label"].pack_forget()
            step3_ui["cancel_sync_label"].config(
                text=lang.t("onboarding_sync_cancel"),
                fg=th.TEXT, cursor="hand2")
            step3_ui["sync_controls"].pack(pady=(2, 0))
            step3_ui["cancel_sync_label"].pack()
            icons.set_text(step3_ui["spinner"], "hourglass-medium", lang.t("checking"),
                           16, th.MUTED, "bold")

            def post(callback):
                try:
                    win.after(0, callback)
                except tk.TclError:
                    pass

            def check():
                try:
                    state, device_ids = onboarding_sync.check_child_devices(
                        assignments, db_project_url, cancel_event,
                        lambda url, did: appwrite_client.check_device_exists(
                            url, did, strict=True),
                        active_sync["merge_confirmed"])
                except Exception as ex:
                    debug_log.log("onboarding_step3:check_device_exists", ex)
                    if cancel_event.is_set():
                        post(lambda: _accounts_check_done(
                            "cancelled", None, assignments, db_project_url,
                            cancel_event))
                    else:
                        message = str(ex)[:160]
                        post(lambda: _accounts_check_failed(message, cancel_event))
                    return
                post(lambda: _accounts_check_done(
                    state, device_ids, assignments, db_project_url, cancel_event))

            threading.Thread(target=check, daemon=True,
                             name="OnboardingAppwriteCheck").start()

        def cancel_accounts_check():
            cancel_event = active_sync["cancel_event"]
            if cancel_event is None or cancel_event.is_set():
                return
            cancel_event.set()
            _accounts_check_done(
                "cancelled", None, active_sync["assignments"],
                active_sync["project_url"], cancel_event)

        active_sync["cancel"] = cancel_accounts_check

        def _finish_accounts_check(cancel_event=None):
            current = active_sync["cancel_event"]
            if cancel_event is not None and current is not cancel_event:
                return False
            if cancel_event is None and current is not None:
                return False
            active_sync["cancel_event"] = None
            active_sync["cancel"] = None
            step3_ui["cancel_sync_label"].pack_forget()
            step3_ui["sync_controls"].pack_forget()
            _set_assignment_widgets_enabled(True)
            step3_ui["cancel_sync_label"].bind(
                "<Button-1>", lambda _e: cancel_accounts_check())
            return True

        def _set_assignment_widgets_enabled(enabled):
            for widget, select_handler in step3_ui["assignment_widgets"]:
                try:
                    if select_handler is None:
                        widget.config(state="normal" if enabled else "disabled")
                    elif enabled:
                        widget.config(cursor="hand2")
                        widget.bind("<Button-1>", select_handler)
                    else:
                        widget.config(cursor="arrow")
                        widget.unbind("<Button-1>")
                except tk.TclError:
                    pass

        def _accounts_check_failed(error, cancel_event):
            if not _finish_accounts_check(cancel_event):
                return
            icons.set_text(
                step3_ui["spinner"], "warning",
                lang.t("onboarding_sync_failed") + f"\n({error})",
                16, th.RED, "bold")
            step3_ui["sync_controls"].pack(pady=(2, 0))
            step3_ui["retry_sync_label"].pack()
            step3_ui["finish_enable"](True)

        def _accounts_check_done(state, device_ids, assignments, db_project_url,
                                 cancel_event=None):
            if not _finish_accounts_check(cancel_event):
                return
            if state == "cancelled":
                icons.set_text(step3_ui["spinner"], "warning",
                               lang.t("onboarding_sync_cancelled"),
                               16, th.MUTED, "bold")
                step3_ui["finish_enable"](True)
            else:
                merge_confirmed = set(
                    active_sync.get("merge_confirmed", set()))
                local_duplicates = active_sync.get("local_duplicates", [])
                unique_names = {}
                for name in local_duplicates + (device_ids or []):
                    clean_name = str(name).strip()
                    if clean_name:
                        unique_names.setdefault(clean_name.lower(), clean_name)
                duplicate_names = list(unique_names.values())
                pending = [
                    name for name in duplicate_names
                    if name.strip().lower() not in merge_confirmed
                ]
                if pending:
                    def accept_merges():
                        merge_confirmed.update(
                            name.strip().lower() for name in pending)
                        _begin_accounts_check(
                            assignments, db_project_url, merge_confirmed,
                            local_duplicates)

                    show_merge_prompt(
                        pending, accept_merges, _merge_prompt_declined)
                    return
                _save_accounts(
                    assignments, db_project_url, step3_ui["spinner"])

        def _save_accounts(assignments, db_project_url, spinner):
            _finish_accounts_check()
            icons.set_text(
                spinner, "check-circle", lang.t("saving"), 16, th.GREEN, "bold")

            # Wiersze w bazie tworzymy poza wątkiem UI: to zapytania sieciowe,
            # a kreator nie może zamarznąć na czas ich trwania.
            child_ids = {sid: cid for sid, _r, _u, _d, cid in assignments}

            def resolve():
                for sid, role, username, device_id, cid in assignments:
                    if role != "child" or not device_id:
                        continue
                    try:
                        if cid:
                            appwrite_client.attach_device_to_child(
                                cid, device_id, device_id)
                        else:
                            child_ids[sid] = (
                                appwrite_client.create_child(username, device_id)
                                or device_id)
                    except Exception:
                        import debug_log
                        debug_log.log("onboarding_step3:child_rows",
                                       detail=f"sid={sid}")
                        child_ids[sid] = cid or device_id

                def done():
                    _save_accounts_local(assignments, db_project_url, spinner,
                                         child_ids)

                try:
                    win.after(0, done)
                except tk.TclError:
                    pass

            threading.Thread(target=resolve, daemon=True,
                             name="OnboardingChildRows").start()

        def _save_accounts_local(assignments, db_project_url, spinner, child_ids):
            try:
                fb_path = paths.FIREBASE_FILE
                fb_cfg = broker_client.safe_read_json(
                    fb_path, "firebase", dict(appwrite_client.DEFAULT_CONFIG))
                fb_cfg["project_url"] = db_project_url
                broker_client.safe_write_json(fb_path, "firebase", fb_cfg)

                for sid, role, username, device_id, _cid in assignments:
                    cid = child_ids.get(sid) or ""
                    accounts_store.set_account(
                        sid, role, username=username,
                        device_id=device_id, display_name=username,
                        child_id=cid or None,
                    )
                    if sid == windows_accounts.get_current_sid():
                        result["role"] = role
                        result["device_id"] = device_id
                        result["display_name"] = username
                        result["child_id"] = cid

                # Jeśli na komputerze jest choć jedno konto dziecka, PIN
                # rodzica jest OBOWIĄZKOWY. Wcześniej można było pominąć
                # PIN, a ekran blokady bez hasha przepuszczał dowolny tekst.
                result["requires_pin"] = (
                    any(role == "child" for _, role, _u, _d, _c in assignments)
                    and not config.has_pin()
                )

                win.after(200, lambda: step4())
            except Exception as ex:
                import debug_log
                debug_log.log("onboarding_step3:save_accounts", ex)
                icons.set_text(
                    spinner, "warning",
                    lang.t("accounts_save_failed", error=str(ex)[:120]),
                    16, th.RED, "bold")
                step3_ui["finish_enable"](True)

        def step4():
            clear()
            set_step_height(700)
            draw_header(4)

            tk.Label(win, text=lang.t("pin_section"),
                     bg=th.BG, fg=th.TEXT,
                     font=("Segoe UI", 16, "bold")).pack(pady=(18, 2))
            tk.Label(win, text=lang.t("new_pin"),
                     bg=th.BG, fg=th.TEXT2,
                     font=("Segoe UI", 10)).pack(pady=(0, 14))

            inner1, _ = rounded_card(win, 104, pad_y=14)
            tk.Label(inner1, text=lang.t("new_pin"),
                     bg=th.CARD, fg=th.MUTED,
                     font=("Segoe UI", 9)).pack(anchor="w", pady=(0, 6))
            p1 = pin_input(inner1)
            p1.pack(fill="x", ipady=12)
            p1.focus_set()

            spacer(10)

            inner2, _ = rounded_card(win, 104, pad_y=14)
            tk.Label(inner2, text=lang.t("repeat_pin"),
                     bg=th.CARD, fg=th.MUTED,
                     font=("Segoe UI", 9)).pack(anchor="w", pady=(0, 6))
            p2 = pin_input(inner2)
            p2.pack(fill="x", ipady=12)

            e_lbl = err_label(win)
            e_lbl.pack(pady=(8, 0))

            spacer(6)
            _cv4, _lbl4, pin_enable = big_btn(win, lang.t("confirm"),
                                              lambda: do_pin(), enabled=False)
            enable_when_filled([p1, p2], pin_enable,
                               extra_check=lambda: len(p1.get()) == 4 and len(p2.get()) == 4)

            spacer(4)
            if result.get("requires_pin"):
                tk.Label(win, text=lang.t("pin_required_note"),
                         bg=th.BG, fg=th.MUTED,
                         font=("Segoe UI", 8), wraplength=W - PAD*2,
                         justify="center").pack()
            else:
                ghost_btn(win, lang.t("skip_pin_btn"), finish).pack()

            def do_pin():
                a, b = p1.get(), p2.get()
                ok, msg = config.validate_pin(a)
                if not ok:
                    e_lbl.config(text=lang.t("err_pin_digits")); return
                if a != b:
                    e_lbl.config(text=lang.t("err_pin_mismatch")); return
                try:
                    config.set_pin(a)
                except Exception as ex:
                    import debug_log
                    debug_log.log("onboarding_pin:set_pin", ex)
                    e_lbl.config(text=lang.t("pin_save_failed", error=str(ex)[:120]))
                    return
                finish()

            p2.bind("<Return>", lambda e: do_pin())

        def finish():
            result["completed"] = True
            win.after(100, lambda: (app_win.destroy(), done.set()))

        step1()
        app_win.deiconify()
        try:
            app_win.attributes("-topmost", True)
        except tk.TclError:
            pass
        app_win.lift()
        app_win.focus_force()

    tk_manager.schedule(_create)
    done.wait(timeout=300)
    return result


def run_quick_account_assign(sid: str, username: str):
    """Lekkie okienko pokazywane, gdy na komputerze loguje się konto
    Windows, które nie zostało jeszcze przypisane do roli rodzica/dziecka
    (np. utworzone już PO przejściu głównego kreatora). Pełny kreator
    (język/Appwrite/PIN) nie jest powtarzany - pytamy tylko o rolę tego
    jednego konta."""
    done = threading.Event()

    def _create():
        th = Theme()
        root = tk_manager.get_root()

        W = 420
        win = tk.Toplevel(root)
        win.title("Jellyfish Parental Controls")
        win.geometry(f"{W}x500")
        win.resizable(False, False)
        win.configure(bg=th.BG)
        win.attributes("-topmost", True)
        tk_manager.keep_on_top(win)
        win.protocol("WM_DELETE_WINDOW", lambda: done.set())
        _set_icon(win)

        PAD = 30

        tk.Frame(win, bg=th.BG, height=22).pack()
        _logo_widget(win, th, 32).pack()
        tk.Label(win, text=lang.t("quick_assign_title"), bg=th.BG, fg=th.TEXT,
                 font=("Segoe UI", 15, "bold")).pack(pady=(10, 2))
        tk.Label(win, text=lang.t("quick_assign_sub"), bg=th.BG, fg=th.MUTED,
                 font=("Segoe UI", 9), wraplength=W - PAD*2,
                 justify="center").pack(pady=(0, 6))
        icons.text_label(win, "user", username, size=18, fg=th.TEXT, bg=th.BG,
                 font=("Segoe UI", 11, "bold")).pack(pady=(4, 16))

        admin_state = {"value": windows_accounts.is_user_admin(username)}
        admin_ack = {"value": False}

        warn_lbl = tk.Label(win, text="", bg=th.BG, fg=th.RED,
                            font=("Segoe UI", 8), wraplength=W - PAD*2,
                            justify="left")
        warn_lbl.pack(padx=PAD, fill="x")

        remove_btn_holder = tk.Frame(win, bg=th.BG)
        remove_btn_holder.pack()

        dev_wrap = tk.Frame(win, bg=th.BG)
        dev_e = {"widget": None}

        pin_wrap = tk.Frame(win, bg=th.BG)
        pin_e = {"widget": None}

        def build_pin_field():
            for w in pin_wrap.winfo_children():
                w.destroy()
            tk.Label(pin_wrap, text=lang.t("admin_pin_label"), bg=th.BG,
                     fg=th.MUTED, font=("Segoe UI", 9)).pack(
                         anchor="w", padx=PAD, pady=(0, 4))
            e = tk.Entry(pin_wrap, bg=th.INPUT_BG, fg=th.INPUT_FG,
                         insertbackground=th.INPUT_FG, show="*",
                         font=("Segoe UI", 12), justify="center",
                         relief="flat", bd=0, highlightthickness=1,
                         highlightbackground=th.BORDER, highlightcolor=th.ACCENT)
            e.pack(fill="x", padx=PAD, ipady=8)
            pin_e["widget"] = e
            pin_wrap.pack(fill="x", pady=(4, 0))
            e.focus_set()

        def build_device_field():
            for w in dev_wrap.winfo_children():
                w.destroy()
            tk.Label(dev_wrap, text=lang.t("device_name_field"), bg=th.BG,
                     fg=th.MUTED, font=("Segoe UI", 9)).pack(
                         anchor="w", padx=PAD, pady=(0, 4))
            e = tk.Entry(dev_wrap, bg=th.INPUT_BG, fg=th.INPUT_FG,
                        insertbackground=th.INPUT_FG, font=("Segoe UI", 11),
                        relief="flat", bd=0, highlightthickness=1,
                        highlightbackground=th.BORDER, highlightcolor=th.ACCENT)
            e.insert(0, username)
            e.pack(fill="x", padx=PAD, ipady=8)
            dev_e["widget"] = e
            dev_wrap.pack(fill="x", pady=(4, 0))

        err_lbl = tk.Label(win, text="", bg=th.BG, fg=th.RED, font=("Segoe UI", 9))

        def choose(role):
            for w in remove_btn_holder.winfo_children():
                w.destroy()
            warn_lbl.config(text="")
            dev_wrap.pack_forget()
            pin_wrap.pack_forget()
            pin_e["widget"] = None
            err_lbl.pack_forget()
            err_lbl.config(text="")

            if role == "child" and admin_state["value"] and not admin_ack["value"]:
                warn_lbl.config(text=lang.t("child_cannot_be_admin"))
                ack_var = tk.BooleanVar(value=False)

                def on_ack():
                    if ack_var.get():
                        admin_ack["value"] = True
                        for w in remove_btn_holder.winfo_children():
                            w.destroy()
                        warn_lbl.config(text="")
                        build_device_field()
                        err_lbl.pack(pady=(6, 0))

                cb = tk.Checkbutton(remove_btn_holder,
                                    text=lang.t("child_is_admin_ack"),
                                    variable=ack_var, command=on_ack,
                                    bg=th.BG, fg=th.TEXT, selectcolor=th.CARD,
                                    activebackground=th.BG,
                                    activeforeground=th.TEXT,
                                    font=("Segoe UI", 9), anchor="w",
                                    wraplength=W - PAD*2 - 40, justify="left")
                cb.pack(pady=8)
                return

            # Bez PIN-u nie ma jak odblokować konta dziecka ani potwierdzić
            # roli rodzica - najpierw trzeba go ustawić w panelu rodzica.
            if not shared_settings.has_pin():
                warn_lbl.config(text=lang.t("quick_assign_need_pin"))
                err_lbl.pack(pady=(6, 0))
                return

            if role == "child":
                build_device_field()
                err_lbl.pack(pady=(6, 0))
                return

            if role in ("parent", "skipped"):
                # Nadanie roli rodzica albo pominięcie kontroli to operacja
                # uprzywilejowana - wymaga PIN-u rodzica. Bez ustawionego
                # PIN-u nie ma czym potwierdzić zgody, więc odmawiamy.
                if not shared_settings.has_pin():
                    warn_lbl.config(text=lang.t("quick_assign_need_pin"))
                    err_lbl.pack(pady=(6, 0))
                    return
                build_pin_field()
                err_lbl.pack(pady=(6, 0))

        btn_row = tk.Frame(win, bg=th.BG)
        btn_row.pack(pady=(0, 6))

        def pill(text, cmd, color, icon="user"):
            b = icons.text_label(btn_row, icon, text, size=16, fg="white", weight="bold",
                        bg=color, font=("Segoe UI", 10, "bold"), cursor="hand2",
                        padx=16, pady=8)
            b.pack(side="left", padx=6)
            b.bind("<Button-1>", lambda e: cmd())
            return b

        def do_save(role):
            if not role:
                err_lbl.config(text=lang.t("quick_assign_select_role"))
                if not err_lbl.winfo_manager():
                    err_lbl.pack(pady=(6, 0))
                return

            if not shared_settings.has_pin():
                err_lbl.config(text=lang.t("quick_assign_need_pin"))
                if not err_lbl.winfo_manager():
                    err_lbl.pack(pady=(6, 0))
                return

            if role in ("parent", "skipped"):
                if not shared_settings.has_pin():
                    err_lbl.config(text=lang.t("quick_assign_need_pin"))
                    if not err_lbl.winfo_manager():
                        err_lbl.pack(pady=(6, 0))
                    return
                pw = pin_e["widget"]
                pin = pw.get().strip() if pw else ""
                if not pin:
                    err_lbl.config(text=lang.t("admin_wrong_pin"))
                    if not err_lbl.winfo_manager():
                        err_lbl.pack(pady=(6, 0))
                    return
                try:
                    ok, locked = shared_settings.verify_pin_result(pin)
                except Exception:
                    ok, locked = False, 0
                if not ok:
                    key = "admin_pin_locked" if locked else "admin_wrong_pin"
                    err_lbl.config(text=lang.t(key, s=int(locked or 0)))
                    if not err_lbl.winfo_manager():
                        err_lbl.pack(pady=(6, 0))
                    return

            device_id = ""
            if role == "child":
                w = dev_e["widget"]
                did = w.get().strip() if w else ""
                if not did:
                    err_lbl.config(text=lang.t("err_device_empty"))
                    if not err_lbl.winfo_manager():
                        err_lbl.pack(pady=(6, 0))
                    return
                if accounts_store.device_id_taken(did, exclude_sid=sid):
                    err_lbl.config(text=lang.t("err_device_taken_local"))
                    if not err_lbl.winfo_manager():
                        err_lbl.pack(pady=(6, 0))
                    return
                device_id = did
            try:
                accounts_store.set_account(sid, role, username=username,
                                           device_id=device_id, display_name=username)
            except Exception as e:
                import debug_log
                debug_log.log("onboarding_quick_assign:set_account", e)
                err_lbl.config(text=lang.t("accounts_save_failed", error=str(e)[:120]))
                if not err_lbl.winfo_manager():
                    err_lbl.pack(pady=(6, 0))
                return
            win.destroy()
            done.set()

        confirm_row = tk.Frame(win, bg=th.BG)
        confirm_row.pack(side="bottom", pady=16)
        confirm_btn = tk.Label(confirm_row, text=lang.t("confirm"),
                               bg=th.SEP, fg=th.MUTED, font=("Segoe UI", 10, "bold"),
                               cursor="hand2", padx=20, pady=8)
        confirm_btn.pack()

        selected = {"role": None}

        def choose_and_track(role):
            selected["role"] = role
            choose(role)
            confirm_btn.config(bg=th.ACCENT, fg="white", cursor="hand2")

        pill(lang.t("role_parent"), lambda: choose_and_track("parent"), th.ACCENT, "users-three")
        pill(lang.t("role_child"), lambda: choose_and_track("child"), th.GREEN, "baby")
        pill(lang.t("role_skipped"), lambda: choose_and_track("skipped"), th.MUTED, "skip-forward")

        confirm_btn.bind("<Button-1>", lambda _e: do_save(selected["role"]))

        win.lift()
        win.focus_force()

    tk_manager.schedule(_create)
    done.wait(timeout=180)
