"""Jellyfish Parental Controls - własny, animowany instalator / deinstalator.

Tryby:
  JellyfishSetup-Windowsx64.exe     instalacja (kreator)
  JellyfishSetup-Windowsx64.exe --silent  instalacja bez okna
  JellyfishSetup-Windowsx64.exe --silent --preserve-data --self-update
                                     aktualizacja w tle bez usuwania danych
  unins000.exe                       deinstalacja (ten sam kod, inny exe)
  unins000.exe --silent              deinstalacja bez okna
  --demo                             tylko do testów: nic nie rusza w systemie
"""
import math
import os
import queue
import random
import sys
import threading
import time
import tkinter as tk
import webbrowser

from PIL import Image, ImageDraw

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import gfx
import ph
import setup_core as core
import strings
from gfx import (S, BG_RIGHT, TEXT, TEXT2, MUTED, ACCENT, ACCENT_HI, CYAN, GREEN, RED,
                 FONT, FONT_SB, lerp_hex, ease_out)
from strings import t

W, H = 840, 560
LEFT_W = 280


def find_asset(name):
    here = os.path.dirname(os.path.abspath(__file__))
    for base in (os.path.join(getattr(sys, "_MEIPASS", ""), "assets"),
                 os.path.join(here, "assets"),
                 os.path.join(os.path.dirname(here), "assets")):
        p = os.path.join(base, name)
        if os.path.isfile(p):
            return p
    return None


class SetupApp:
    def __init__(self, mode="install", payload=None, from_temp=False, root=None):
        self.mode = mode                      # "install" | "uninstall"
        self.preserve_data = False            # True = aktualizacja bez zmiany konfiguracji
        self.payload = payload
        self.from_temp = from_temp
        self.q = queue.Queue()
        self.worker = None
        self.busy = False
        self.error_text = None
        self._page = None
        self._page_name = None
        self._closing = False

        self._dpi_awareness()
        self.root = root or tk.Tk()
        r = self.root
        try:
            sc = r.winfo_fpixels("1i") / 96.0
        except Exception:
            sc = 1.0
        gfx.set_scale(max(1.0, sc))
        r.title(t("title") if mode == "install" else t("un_h"))
        r.configure(bg=BG_RIGHT)
        r.resizable(False, False)
        self.w, self.h = S(W), S(H)
        sw, sh = r.winfo_screenwidth(), r.winfo_screenheight()
        r.geometry(f"{self.w}x{self.h}+{max(0, (sw - self.w) // 2)}+{max(0, (sh - self.h) // 3)}")
        r.protocol("WM_DELETE_WINDOW", self.on_close)
        self._set_window_icon()

        self.left = tk.Canvas(r, width=S(LEFT_W), height=self.h, highlightthickness=0, bd=0,
                              bg="#0f172a")
        self.left.place(x=0, y=0)
        self.right = tk.Frame(r, bg=BG_RIGHT, width=self.w - S(LEFT_W), height=self.h)
        self.right.place(x=S(LEFT_W), y=0)
        self.right.pack_propagate(False)
        self._build_left()

    # ----------------------------------------------------------- okno -------
    def _dpi_awareness(self):
        try:
            import ctypes
            try:
                ctypes.windll.shcore.SetProcessDpiAwareness(2)
            except Exception:
                ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass

    def _set_window_icon(self):
        try:
            p = find_asset("logo.png")
            if p:
                img = Image.open(p).convert("RGBA").resize((64, 64), Image.LANCZOS)
                self._win_icon = gfx.tkimg(img)
                self.root.iconphoto(True, self._win_icon)
            ico = find_asset(os.path.join("icons", "icon.ico"))
            if ico and sys.platform == "win32":
                self.root.iconbitmap(ico)
        except Exception:
            pass

    def on_close(self):
        if self.busy:
            return  # nie zamykamy w trakcie instalacji
        self._closing = True
        self.root.destroy()

    # ------------------------------------------------------ panel lewy ------
    def _build_left(self):
        c = self.left
        lw, lh = S(LEFT_W), self.h
        bg = gfx.gradient_img(lw, lh, "#241a5e", "#0b1020",
                              glow=(lw * 0.5, lh * 0.30, lw * 0.9, "#6d4aff", 120))
        self._left_bg = gfx.tkimg(bg)
        c.create_image(0, 0, anchor="nw", image=self._left_bg)

        # bąbelki
        self._bubble_sprites = []
        for sz in (10, 16, 24, 34):
            s = S(sz)
            ss = 4
            im = Image.new("RGBA", (s * ss, s * ss), (0, 0, 0, 0))
            d = ImageDraw.Draw(im)
            d.ellipse([ss, ss, s * ss - ss, s * ss - ss], fill=(160, 190, 255, 22),
                      outline=(190, 215, 255, 110), width=max(2, ss))
            d.arc([s * ss * 0.2, s * ss * 0.2, s * ss * 0.7, s * ss * 0.7], 200, 260,
                  fill=(255, 255, 255, 170), width=ss)
            self._bubble_sprites.append(gfx.tkimg(im.resize((s, s), Image.LANCZOS)))
        self._bubbles = []
        rnd = random.Random(7)
        for i in range(16):
            spr = rnd.choice(self._bubble_sprites)
            item = c.create_image(0, 0, image=spr, anchor="center")
            self._bubbles.append({
                "item": item,
                "x": rnd.uniform(0.08, 0.92) * lw,
                "y": rnd.uniform(0, 1) * lh,
                "v": rnd.uniform(0.35, 1.1) * gfx._SCALE[0],
                "ph": rnd.uniform(0, 6.28),
                "amp": rnd.uniform(6, 20) * gfx._SCALE[0],
            })

        # logo + pulsujące pierścienie
        self._logo_cx, self._logo_cy = lw / 2, S(122)
        self._rings = []
        rsize = S(210)
        for k in range(30):
            tt = k / 30
            ss = 3
            im = Image.new("RGBA", (rsize * ss, rsize * ss), (0, 0, 0, 0))
            d = ImageDraw.Draw(im)
            r_ = (0.36 + 0.64 * ease_out(tt)) * rsize * ss / 2
            a = int(120 * (1 - tt) ** 1.5)
            d.ellipse([rsize * ss / 2 - r_, rsize * ss / 2 - r_, rsize * ss / 2 + r_, rsize * ss / 2 + r_],
                      outline=(150, 130, 255, a), width=2 * ss)
            self._rings.append(gfx.tkimg(im.resize((rsize, rsize), Image.LANCZOS)))
        self._ring_items = [c.create_image(self._logo_cx, self._logo_cy, anchor="center"),
                            c.create_image(self._logo_cx, self._logo_cy, anchor="center")]

        self._logo_frames = []
        lp = find_asset("logo.png")
        base = None
        if lp:
            try:
                base = Image.open(lp).convert("RGBA")
            except Exception:
                base = None
        if base is None:
            base = ph.pil("fish-simple", 256, "#38bdf8", "fill")
        for i in range(24):
            tt = 0.5 - 0.5 * math.cos(2 * math.pi * i / 24)
            sz = int(S(104) * (1 + 0.06 * tt))
            ss = 3
            disc = Image.new("RGBA", (sz * ss, sz * ss), (0, 0, 0, 0))
            dd = ImageDraw.Draw(disc)
            dd.ellipse([0, 0, sz * ss - 1, sz * ss - 1], fill=(238, 242, 255, 255))
            # delikatny gradient: ciemniejszy dół
            shade = Image.new("RGBA", (sz * ss, sz * ss), (0, 0, 0, 0))
            sd = ImageDraw.Draw(shade)
            for k in range(0, sz * ss, 2):
                a = int(70 * (k / (sz * ss)) ** 2)
                sd.line([(0, k), (sz * ss, k)], fill=(129, 140, 248, a), width=2)
            mask = Image.new("L", (sz * ss, sz * ss), 0)
            ImageDraw.Draw(mask).ellipse([0, 0, sz * ss - 1, sz * ss - 1], fill=255)
            disc = Image.alpha_composite(disc, Image.composite(shade, Image.new("RGBA", shade.size, (0, 0, 0, 0)), mask))
            lg = base.resize((int(sz * ss * 0.70), int(sz * ss * 0.70)), Image.LANCZOS)
            disc.alpha_composite(lg, ((sz * ss - lg.width) // 2, (sz * ss - lg.height) // 2))
            self._logo_frames.append(gfx.tkimg(disc.resize((sz, sz), Image.LANCZOS)))
        self._logo_item = c.create_image(self._logo_cx, self._logo_cy, anchor="center")

        c.create_text(lw / 2, S(250), text="Jellyfish", font=(FONT_SB, 20), fill="#ffffff")
        c.create_text(lw / 2, S(276), text="Parental Controls", font=(FONT, 10), fill="#a5b4fc")

        # kroki
        self._step_names = (["step_welcome", "step_terms", "step_install", "step_done"]
                            if self.mode == "install" else ["un_h", "us_files", "un_done_h"])
        self._step_items = []
        y0 = S(330)
        for i, key in enumerate(self._step_names):
            y = y0 + i * S(40)
            ic = c.create_image(S(46), y, anchor="center")
            tx = c.create_text(S(72), y, text=t(key), anchor="w", font=(FONT, 10), fill="#7f8bb0")
            if i < len(self._step_names) - 1:
                c.create_line(S(46), y + S(14), S(46), y + S(26), fill="#2b3566", width=S(2))
            self._step_items.append((ic, tx))
        self.left_state = 0
        self._left_progress = 0.0
        self._paint_steps()

        c.create_text(lw / 2, self.h - S(22), text=f"{t('version')} {core.app_version()}",
                      font=(FONT, 8), fill="#5d6a92")
        self._tick_n = 0
        self._left_loop()

    def set_left_step(self, idx):
        self.left_state = idx
        self._paint_steps()

    def _paint_steps(self):
        c = self.left
        n = len(self._step_items)
        for i, (ic, tx) in enumerate(self._step_items):
            if i < self.left_state or (self.left_state >= n - 1 and i == n - 1 and self._page_name in ("done", "undone")):
                c.itemconfig(ic, image=gfx.icon("check-circle", S(22), GREEN, "fill"))
                c.itemconfig(tx, fill="#c7d2fe", font=(FONT, 10))
            elif i == self.left_state:
                c.itemconfig(ic, image=gfx.icon("circle-dashed" if False else "record", S(22), "#ffffff", "fill"))
                c.itemconfig(tx, fill="#ffffff", font=(FONT_SB, 10))
            else:
                c.itemconfig(ic, image=gfx.icon("circle", S(22), "#3a4580", "regular"))
                c.itemconfig(tx, fill="#7f8bb0", font=(FONT, 10))

    def _left_loop(self):
        if self._closing:
            return
        c = self.left
        self._tick_n += 1
        n = self._tick_n
        lw, lh = S(LEFT_W), self.h
        for b in self._bubbles:
            b["y"] -= b["v"]
            if b["y"] < -S(40):
                b["y"] = lh + S(30)
                b["x"] = random.uniform(0.08, 0.92) * lw
            x = b["x"] + math.sin(n * 0.03 + b["ph"]) * b["amp"]
            c.coords(b["item"], x, b["y"])
        c.itemconfig(self._logo_item, image=self._logo_frames[n % len(self._logo_frames) if False else int((n / 2) % 24)])
        c.coords(self._logo_item, self._logo_cx, self._logo_cy + math.sin(n * 0.05) * S(3))
        for k, it in enumerate(self._ring_items):
            idx = (n // 1 + k * 15) % len(self._rings)
            c.itemconfig(it, image=self._rings[idx])
            c.coords(it, self._logo_cx, self._logo_cy + math.sin(n * 0.05) * S(3))
        try:
            self.root.after(50, self._left_loop)
        except tk.TclError:
            pass

    # ---------------------------------------------------------- strony ------
    def show_page(self, name, builder, direction=1):
        old = self._page
        self._page_name = name
        self._paint_steps()
        page = tk.Frame(self.right, bg=BG_RIGHT, width=self.right.winfo_reqwidth() or (self.w - S(LEFT_W)),
                        height=self.h)
        page.pack_propagate(False)
        builder(page)
        self._page = page
        if old is not None:
            try:
                old.place_forget()
                old.destroy()
            except tk.TclError:
                pass
        w = self.w - S(LEFT_W)
        start = S(46) * direction
        page.place(x=start, y=0, width=w, height=self.h)
        t0 = time.monotonic()
        dur = 0.22

        def step():
            if page is not self._page:
                return
            p = min(1.0, (time.monotonic() - t0) / dur)
            page.place(x=int(start * (1 - ease_out(p))), y=0, width=w, height=self.h)
            if p < 1.0:
                self.root.after(16, step)
        step()

    def _header(self, page, icon_name, title, subtitle, accent=ACCENT):
        pad = S(44)
        badge = tk.Canvas(page, width=S(52), height=S(52), bg=BG_RIGHT, highlightthickness=0)
        badge.create_image(0, 0, anchor="nw",
                           image=gfx.rrect_img(S(52), S(52), S(16), lerp_hex(BG_RIGHT, accent, 0.22)))
        badge.create_image(S(26), S(26), image=gfx.icon(icon_name, S(28), lerp_hex(accent, "#ffffff", 0.35), "bold"))
        badge.place(x=pad, y=S(46))
        tk.Label(page, text=title, bg=BG_RIGHT, fg=TEXT, font=(FONT_SB, 21), anchor="w").place(
            x=pad, y=S(112))
        tk.Label(page, text=subtitle, bg=BG_RIGHT, fg=MUTED, font=(FONT, 10), anchor="nw",
                 justify="left", wraplength=self.w - S(LEFT_W) - pad * 2).place(x=pad, y=S(154))

    def _footer(self, page, buttons):
        """buttons: lista Btn-ów od prawej do lewej."""
        pw = self.w - S(LEFT_W)
        x = pw - S(44)
        for b in buttons:
            x -= b.w
            b.place(x=x, y=self.h - S(44) - b.h)
            x -= S(12)

    # --- strona: powitanie ---
    def page_welcome(self, direction=1):
        def build(p):
            self._header(p, "sparkle", t("welcome_h"), t("welcome_p"))
            y = S(250)
            for icon_name, key in (("clock-countdown", "feat1"), ("shield-check", "feat2"),
                                   ("device-mobile", "feat3")):
                row = tk.Frame(p, bg=BG_RIGHT)
                row.place(x=S(44), y=y)
                gfx_img = gfx.icon(icon_name, S(24), CYAN, "bold")
                lb = tk.Label(row, image=gfx_img, bg=BG_RIGHT)
                lb.image = gfx_img
                lb.pack(side="left")
                tk.Label(row, text=t(key), bg=BG_RIGHT, fg=TEXT2, font=(FONT, 11)).pack(side="left", padx=(S(12), 0))
                y += S(46)
            nxt = gfx.Btn(p, t("btn_next"), self._after_welcome, w=150, icon_name="arrow-right", icon_right=True)
            self._footer(p, [nxt])
        self.set_left_step(0)
        self.show_page("welcome", build, direction)

    def _after_welcome(self):
        if core.previous_install_detected():
            self.page_previous()
        else:
            self.page_terms()

    # --- strona: wykryto starą instalację ---
    def page_previous(self):
        choice = {"v": 0}

        def build(p):
            self._header(p, "arrows-clockwise", t("prev_h"), t("prev_p"))
            c0 = gfx.OptionCard(p, t("prev_update"), t("prev_update_d"),
                                "arrow-clockwise", lambda c: select(0), h=74)
            c1 = gfx.OptionCard(p, t("prev_repair"), t("prev_repair_d"),
                                "wrench", lambda c: select(1), h=74)
            c2 = gfx.OptionCard(p, t("prev_remove"), t("prev_remove_d"),
                                "trash", lambda c: select(2), accent=RED, h=74)
            c0.place(x=S(44), y=S(226))
            c1.place(x=S(44), y=S(306))
            c2.place(x=S(44), y=S(386))
            cards = [c0, c1, c2]
            actions = (
                (t("btn_update"), "arrow-clockwise", "primary"),
                (t("btn_next"), "arrow-right", "primary"),
                (t("btn_uninstall"), "trash", "danger"),
            )

            def select(i):
                choice["v"] = i
                for k, c in enumerate(cards):
                    c.set_selected(k == i)
                text, icon_name, kind = actions[i]
                go.text = text
                go.kind = kind
                go.icon_name = icon_name
                go._render()
            c0.set_selected(True)
            back = gfx.Btn(p, t("btn_back"), lambda: self.page_welcome(-1), w=110, kind="ghost", icon_name="arrow-left")
            go = gfx.Btn(p, t("btn_update"), lambda: proceed(), w=160,
                         icon_name="arrow-clockwise", icon_right=True)
            self._footer(p, [go, back])

            def proceed():
                if choice["v"] == 2:
                    self._run_old_uninstaller()
                else:
                    # 0 = aktualizacja (config\, data\ i assets\ zostają),
                    # 1 = naprawa (pełne zastąpienie plików).
                    self.preserve_data = (choice["v"] == 0)
                    # Aktualizacja istniejącej, SKONFIGUROWANEJ instalacji nie
                    # pokazuje ekranów pierwszego uruchomienia (zgody, folder
                    # docelowy) - od razu instaluje nowe pliki. Wyjątek: brak
                    # jakiejkolwiek konfiguracji (np. zostały tylko pliki
                    # programu), wtedy trzeba przejść normalną ścieżkę.
                    if self.preserve_data and core.configuration_detected():
                        self.start_run()
                    else:
                        self.page_terms()
        self.set_left_step(0)
        self.show_page("previous", build)

    def _run_old_uninstaller(self):
        import subprocess
        exe = os.path.join(core.APP_DIR, core.UNINSTALL_EXE)
        try:
            if core.DRYRUN:
                core.log("dry-run: uruchomiłbym " + exe)
            else:
                subprocess.Popen([exe])
        except Exception as e:
            core.log(f"uninstaller launch failed: {e}")
        self.root.destroy()

    # --- strona: zgody ---
    def page_terms(self):
        def build(p):
            self._header(p, "seal-check", t("terms_h"), t("terms_p"))
            state = {}

            def changed():
                nxt.set_enabled(state["a"].checked and state["b"].checked)
            a = gfx.CheckCard(p, t("terms_tos"), t("terms_open"), lambda: webbrowser.open(core.TERMS_URL), changed)
            b = gfx.CheckCard(p, t("terms_priv"), t("terms_open"), lambda: webbrowser.open(core.PRIVACY_URL), changed)
            state["a"], state["b"] = a, b
            a.place(x=S(44), y=S(236))
            b.place(x=S(44), y=S(314))
            tk.Label(p, text=t("dest"), bg=BG_RIGHT, fg=MUTED, font=(FONT, 8)).place(x=S(46), y=S(398))
            tk.Label(p, text=core.APP_DIR, bg=BG_RIGHT, fg=TEXT2, font=("Consolas", 9)).place(x=S(46), y=S(418))
            back = gfx.Btn(p, t("btn_back"), lambda: self.page_welcome(-1), w=110, kind="ghost", icon_name="arrow-left")
            nxt = gfx.Btn(p, t("btn_install"), self.start_run, w=160, icon_name="download-simple", enabled=False)
            self._footer(p, [nxt, back])
        self.set_left_step(1)
        self.show_page("terms", build)

    # --- strona: instalacja / deinstalacja (wspólna) ---
    def start_run(self):
        if self.mode == "install":
            steps = core.install_steps(self.payload, preserve_data=self.preserve_data)
            labels = [t(k) for k, _w, _f in steps]
            if self.preserve_data:
                labels = [t("s_update_clean") if k == "s_clean" else lab
                          for (k, _w, _f), lab in zip(steps, labels)]
            title, sub, ic = t("inst_h"), t("inst_p"), "download-simple"
            left_idx = 2
        else:
            steps = core.uninstall_steps()
            labels = [t(k) for k, _w, _f in steps]
            title, sub, ic = t("un_h"), t("un_p"), "trash"
            left_idx = 1
        self._steps = steps
        self.busy = True
        self.set_left_step(left_idx)

        def build(p):
            self._header(p, ic, title, sub, accent=ACCENT if self.mode == "install" else RED)
            self.ring = gfx.Ring(p, 176)
            self.ring.place(x=S(44), y=S(236))
            self.steplist = gfx.StepList(p, labels, w=290, row_h=44)
            self.steplist.place(x=S(44) + S(176) + S(30), y=S(236) + max(0, (S(176) - S(44) * len(labels)) // 2))
        self.show_page("run", build)
        self._pending = []
        self._next_ok = 0.0
        self._applied_done = 0
        self._finished = False
        self.worker = threading.Thread(target=self._work, daemon=True)
        self.worker.start()
        self.root.after(30, self._poll)

    def _work(self):
        try:
            total_w = sum(w for _k, w, _f in self._steps)
            base = 0.0
            for i, (key, wgt, fn) in enumerate(self._steps):
                self.q.put(("start", i))

                def prog(f, base=base, wgt=wgt):
                    self.q.put(("prog", (base + wgt * f) / total_w))
                fn(prog)
                base += wgt
                self.q.put(("done", i, base / total_w))
            self.q.put(("finished",))
        except Exception as e:  # noqa
            import traceback
            core.log("ERROR: " + traceback.format_exc())
            self.q.put(("error", str(e)))

    def _poll(self):
        if self._closing:
            return
        try:
            while True:
                self._pending.append(self.q.get_nowait())
        except queue.Empty:
            pass
        now = time.monotonic()
        while self._pending:
            ev = self._pending[0]
            kind = ev[0]
            if kind == "prog":
                self.ring.set_value(ev[1] * 0.999)
                self._pending.pop(0)
            elif kind in ("start", "done", "finished", "error") and now < self._next_ok:
                break
            else:
                self._pending.pop(0)
                if kind == "start":
                    self.steplist.set_state(ev[1], "active")
                    self._next_ok = now + 0.45
                elif kind == "done":
                    self.steplist.set_state(ev[1], "done")
                    self.ring.set_value(ev[2])
                    self._next_ok = now + 0.12
                elif kind == "finished":
                    self.ring.set_value(1.0)
                    self._finished = True
                    self.root.after(900, self._after_run)
                    return
                elif kind == "error":
                    self.busy = False
                    self.error_text = ev[1]
                    self.page_error()
                    return
        self.root.after(30, self._poll)

    def _after_run(self):
        self.busy = False
        if self.mode == "install":
            self.page_done()
        else:
            self.page_undone()

    # --- strona: gotowe ---
    def page_done(self):
        def build(p):
            self._header(p, "check", t("done_h"), t("done_p"), accent=GREEN)
            cv = tk.Canvas(p, width=S(176), height=S(176), bg=BG_RIGHT, highlightthickness=0)
            cv.place(x=S(44), y=S(236))
            self._check_anim(cv, S(176), p)
            fin = gfx.Btn(p, t("btn_finish"), self.on_close, w=150, icon_name="check")
            self._footer(p, [fin])
        self.set_left_step(3)
        self.show_page("done", build)

    def page_undone(self):
        def build(p):
            self._header(p, "check", t("un_done_h"), t("un_done_p"), accent=GREEN)
            cv = tk.Canvas(p, width=S(176), height=S(176), bg=BG_RIGHT, highlightthickness=0)
            cv.place(x=S(44), y=S(236))
            self._check_anim(cv, S(176), p)
            fin = gfx.Btn(p, t("btn_close"), self._close_undone, w=150, icon_name="check")
            self._footer(p, [fin])
        self.set_left_step(2)
        self.show_page("undone", build)

    def _close_undone(self):
        core.schedule_self_delete()
        self.on_close()

    def _check_anim(self, cv, size, owner):
        """Rysowany okrąg + znaczek + rozbłysk konfetti."""
        item = cv.create_image(size / 2, size / 2, anchor="center")
        parts = []
        rnd = random.Random(3)
        cols = [GREEN, CYAN, ACCENT_HI, "#facc15", "#f472b6"]
        for _ in range(26):
            ang = rnd.uniform(0, 6.283)
            sp = rnd.uniform(1.6, 4.2) * gfx._SCALE[0]
            it = cv.create_oval(0, 0, 0, 0, fill=rnd.choice(cols), outline="")
            parts.append([it, size / 2, size / 2, math.cos(ang) * sp, math.sin(ang) * sp - 1.2, rnd.uniform(2, 4.5)])
        t0 = time.monotonic()

        def frame():
            if self._page is not owner:
                return
            el = time.monotonic() - t0
            p1 = min(1.0, el / 0.7)
            p2 = min(1.0, max(0.0, (el - 0.55) / 0.45))
            ss = 3
            n = size * ss
            im = Image.new("RGBA", (n, n), (0, 0, 0, 0))
            d = ImageDraw.Draw(im)
            pad = S(18) * ss
            wdt = S(10) * ss
            box = [pad, pad, n - pad, n - pad]
            d.ellipse(box, outline="#14301f", width=wdt)
            if p1 > 0:
                d.arc(box, -90, -90 + 360 * ease_out(p1), fill=GREEN, width=wdt)
            if p2 > 0:
                P = [(0.30 * n, 0.52 * n), (0.45 * n, 0.67 * n), (0.72 * n, 0.37 * n)]
                s1, s2 = math.dist(P[0], P[1]), math.dist(P[1], P[2])
                cur = (s1 + s2) * ease_out(p2)
                path = [P[0]]
                if cur <= s1:
                    f = cur / s1
                    path.append((P[0][0] + (P[1][0] - P[0][0]) * f, P[0][1] + (P[1][1] - P[0][1]) * f))
                else:
                    path.append(P[1])
                    f = (cur - s1) / s2
                    path.append((P[1][0] + (P[2][0] - P[1][0]) * f, P[1][1] + (P[2][1] - P[1][1]) * f))
                d.line(path, fill="#ffffff", width=int(S(11) * ss), joint="curve")
                for q in (path[0], path[-1]):
                    r = S(5.5) * ss
                    d.ellipse([q[0] - r, q[1] - r, q[0] + r, q[1] + r], fill="#ffffff")
            cv.itemconfig(item, image=gfx.tkimg(im.resize((size, size), Image.LANCZOS)))
            # konfetti po narysowaniu znaczka
            if el > 0.9:
                k = el - 0.9
                for it, x, y, vx, vy, r in parts:
                    px = x + vx * k * 60
                    py = y + vy * k * 60 + 90 * k * k * gfx._SCALE[0]
                    fade = max(0.0, 1 - k / 1.3)
                    cv.coords(it, px - r, py - r, px + r, py + r)
                    cv.itemconfig(it, state="normal" if fade > 0 else "hidden")
            if el < 3.0:
                cv.after(24, frame)
        cv.after(40, frame)

    # --- strona: błąd ---
    def page_error(self):
        self.set_left_step(2 if self.mode == "install" else 1)

        def build(p):
            self._header(p, "warning-circle", t("err_h"), t("err_p"), accent=RED)
            tk.Label(p, text=core.LOG_PATH, bg=BG_RIGHT, fg=CYAN, font=("Consolas", 9),
                     wraplength=self.w - S(LEFT_W) - S(88), justify="left").place(x=S(44), y=S(214))
            box = tk.Text(p, bg="#10182b", fg=TEXT2, relief="flat", font=("Consolas", 9),
                          wrap="word", highlightthickness=1, highlightbackground="#25314d")
            box.insert("1.0", self.error_text or "")
            box.configure(state="disabled")
            box.place(x=S(44), y=S(250), width=self.w - S(LEFT_W) - S(88), height=S(190))
            close = gfx.Btn(p, t("btn_close"), self.on_close, w=130, kind="ghost", icon_name="x")
            retry = gfx.Btn(p, t("btn_retry"), self.start_run, w=170, icon_name="arrow-clockwise")
            self._footer(p, [retry, close])
        self.show_page("error", build)

    # --- strona: potwierdzenie deinstalacji ---
    def page_uninstall_confirm(self):
        def build(p):
            self._header(p, "trash", t("un_confirm_h"), t("un_confirm_p"), accent=RED)
            tk.Label(p, text=core.APP_DIR, bg=BG_RIGHT, fg=TEXT2, font=("Consolas", 9)).place(x=S(46), y=S(250))
            cancel = gfx.Btn(p, t("btn_cancel"), self.on_close, w=130, kind="ghost", icon_name="x")
            go = gfx.Btn(p, t("btn_uninstall"), self.start_run, w=170, kind="danger", icon_name="trash")
            self._footer(p, [go, cancel])
        self.set_left_step(0)
        self.show_page("uninstall_confirm", build)

    def run(self):
        self.root.mainloop()


# ------------------------------------------------------------------- main ---
def _close_splash():
    """Chowa okno startowe PyInstaller (bezpieczne takze poza buildem splash)."""
    try:
        import pyi_splash
        if pyi_splash.is_alive():
            pyi_splash.close()
    except Exception:
        pass


def run_silent(mode, payload, preserve_data=False):
    steps = (core.install_steps(payload, preserve_data=preserve_data)
             if mode == "install" else core.uninstall_steps())
    for _k, _w, fn in steps:
        fn(lambda f: None)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    strings.set_language(strings.detect_language())
    if "--demo" in argv:
        core.enable_dryrun()
    exe_name = os.path.basename(sys.executable if getattr(sys, "frozen", False) else sys.argv[0]).lower()
    mode = "uninstall" if ("--uninstall" in argv or exe_name.startswith(("unins", "jf_unins"))) else "install"
    silent = "--silent" in argv or "/S" in argv or "/VERYSILENT" in argv or "/SILENT" in argv
    from_temp = "--from-temp" in argv
    preserve_data = "--preserve-data" in argv
    self_update = "--self-update" in argv

    if silent:
        _close_splash()

    if preserve_data and (mode != "install" or not silent):
        _close_splash()
        core.log("--preserve-data is supported only for silent installs")
        return 4
    if self_update and (mode != "install" or not silent or not preserve_data):
        _close_splash()
        core.log("--self-update requires a silent data-preserving install")
        return 4

    if not core.is_admin():
        _close_splash()
        import ctypes
        try:
            ctypes.windll.user32.MessageBoxW(0, t("need_admin"), t("title"), 0x10)
        except Exception:
            print(t("need_admin"))
        return 1
    if not core.is_64bit_ok():
        _close_splash()
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, t("need_64"), t("title"), 0x10)
        except Exception:
            pass
        return 1

    payload = core.find_payload()
    if mode == "install" and not os.path.isfile(payload):
        _close_splash()
        core.log("brak payload.zip: " + payload)
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(
                0,
                "payload.zip not found next to the installer:\n" + payload,
                t("title"), 0x10)
        except Exception:
            print("payload.zip not found: " + payload)
        return 2

    if mode == "uninstall" and not from_temp and not core.DRYRUN and getattr(sys, "frozen", False):
        # skopiuj się do %TEMP% i uruchom stamtąd (nie da się skasować własnego exe)
        _close_splash()
        core.relaunch_uninstaller_from_temp(["--silent"] if silent else [])
        return 0

    if silent:
        try:
            run_silent(mode, payload, preserve_data=preserve_data)
            if self_update:
                core.schedule_self_update_cleanup()
            if mode == "uninstall":
                core.schedule_self_delete()
            return 0
        except Exception:
            import traceback
            core.log("ERROR: " + traceback.format_exc())
            return 3

    try:
        app = SetupApp(mode=mode, payload=payload, from_temp=from_temp)
        if mode == "install":
            app.page_welcome()
        else:
            app.page_uninstall_confirm()
        # Najpierw pokaz gotowe okno kreatora, dopiero potem chowamy splash.
        try:
            app.root.update()
        except Exception:
            pass
        _close_splash()
        app.run()
    finally:
        _close_splash()
    return 0


if __name__ == "__main__":
    sys.exit(main())
