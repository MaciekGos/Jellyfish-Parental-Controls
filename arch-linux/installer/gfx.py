"""Mały zestaw widgetów rysowanych z obrazów PIL (wygładzone krawędzie) i
animowanych przez after(): przyciski, karty zgód, karty wyboru, pierścień
postępu, lista kroków. Tylko tkinter + Pillow."""
import math
import tkinter as tk
from tkinter import font as tkfont

from PIL import Image, ImageDraw, ImageTk

import ph

# ------------------------------------------------------------------ paleta --
BG_RIGHT = "#0b1220"
CARD = "#131c31"
CARD_HOVER = "#18233d"
BORDER = "#25314d"
TEXT = "#f1f5f9"
TEXT2 = "#cbd5e1"
MUTED = "#8492ac"
ACCENT = "#7c3aed"
ACCENT_HI = "#9061f9"
ACCENT_SOFT = "#2a1f5c"
CYAN = "#38bdf8"
GREEN = "#22c55e"
RED = "#ef4444"
DISABLED = "#1d2740"

FONT = "Segoe UI"
FONT_SB = "Segoe UI Semibold"

_SCALE = [1.0]


def set_scale(s: float):
    _SCALE[0] = s


def S(v) -> int:
    return int(round(v * _SCALE[0]))


def ease_out(t: float) -> float:
    return 1 - (1 - t) ** 3


def ease_in_out(t: float) -> float:
    return 3 * t * t - 2 * t * t * t


def hex_rgb(c: str):
    c = c.lstrip("#")
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))


def lerp_hex(a: str, b: str, t: float) -> str:
    ra, rb = hex_rgb(a), hex_rgb(b)
    return "#%02x%02x%02x" % tuple(int(round(x + (y - x) * t)) for x, y in zip(ra, rb))


# ------------------------------------------------------------ obrazy PIL ----
_img_cache = {}
_keep = []


def tkimg(img: Image.Image):
    p = ImageTk.PhotoImage(img)
    _keep.append(p)
    if len(_keep) > 4000:
        del _keep[:1000]
    return p


def rrect_img(w, h, r, fill, outline=None, ow=0, ss=3):
    key = ("rr", w, h, r, fill, outline, ow)
    if key in _img_cache:
        return _img_cache[key]
    big = Image.new("RGBA", (w * ss, h * ss), (0, 0, 0, 0))
    d = ImageDraw.Draw(big)
    d.rounded_rectangle([0, 0, w * ss - 1, h * ss - 1], r * ss, fill=fill,
                        outline=outline, width=ow * ss)
    img = big.resize((w, h), Image.LANCZOS)
    ph_img = tkimg(img)
    _img_cache[key] = ph_img
    return ph_img


def icon(name, size, color, weight="regular"):
    key = ("ic", name, size, color, weight)
    if key in _img_cache:
        return _img_cache[key]
    im = ph.pil(name, size, color, weight)
    p = tkimg(im) if im is not None else None
    _img_cache[key] = p
    return p


def spinner_frames(size, color, n=16):
    key = ("sp", size, color, n)
    if key in _img_cache:
        return _img_cache[key]
    base = ph.pil("circle-notch", size * 2, color, "bold")
    frames = []
    if base is not None:
        for i in range(n):
            im = base.rotate(-360.0 * i / n, resample=Image.BICUBIC)
            frames.append(tkimg(im.resize((size, size), Image.LANCZOS)))
    _img_cache[key] = frames
    return frames


def gradient_img(w, h, top, bottom, glow=None):
    img = Image.new("RGB", (w, h))
    px = img.load()
    a, b = hex_rgb(top), hex_rgb(bottom)
    for y in range(h):
        t = y / max(1, h - 1)
        c = tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))
        for x in range(w):
            px[x, y] = c
    img = img.convert("RGBA")
    if glow:
        gx, gy, gr, gc, ga = glow
        g = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        gd = ImageDraw.Draw(g)
        steps = 40
        rgb = hex_rgb(gc)
        for i in range(steps, 0, -1):
            rr = gr * i / steps
            alpha = int(ga * (1 - i / steps) ** 1.6 / 1.0)
            gd.ellipse([gx - rr, gy - rr, gx + rr, gy + rr], fill=rgb + (alpha,))
        img = Image.alpha_composite(img, g)
    return img


# --------------------------------------------------------------- przycisk ---
class Btn(tk.Canvas):
    """Zaokrąglony przycisk z płynną animacją najechania i wciśnięcia."""

    def __init__(self, parent, text, command, w=150, h=42, icon_name=None,
                 kind="primary", bg=BG_RIGHT, icon_right=False, enabled=True):
        super().__init__(parent, width=S(w), height=S(h), bg=bg, highlightthickness=0, bd=0)
        self.w, self.h = S(w), S(h)
        self.text, self.command, self.kind = text, command, kind
        self.icon_name, self.icon_right = icon_name, icon_right
        self._enabled = enabled
        self._t = 0.0
        self._target = 0.0
        self._press = False
        self._anim = False
        self._font = tkfont.Font(family=FONT_SB, size=10)
        self._bg_item = self.create_image(0, 0, anchor="nw")
        self._ic_item = self.create_image(0, 0, anchor="center")
        self._tx_item = self.create_text(0, 0, text=text, font=self._font, anchor="center")
        self.bind("<Enter>", lambda e: self._set_target(1.0))
        self.bind("<Leave>", lambda e: (setattr(self, "_press", False), self._set_target(0.0)))
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)
        self._render()

    # kolory
    def _colors(self):
        if not self._enabled:
            return DISABLED, MUTED, None
        if self.kind == "primary":
            return lerp_hex(ACCENT, ACCENT_HI, self._t), "#ffffff", None
        if self.kind == "danger":
            return lerp_hex("#dc2626", "#ef4444", self._t), "#ffffff", None
        # ghost
        return lerp_hex(BG_RIGHT, CARD_HOVER, self._t), lerp_hex(TEXT2, "#ffffff", self._t), \
            lerp_hex(BORDER, MUTED, self._t)

    def _render(self):
        fill, fg, outline = self._colors()
        r = S(10)
        im = rrect_img(self.w, self.h, r, fill, outline, 1 if outline else 0)
        self.itemconfig(self._bg_item, image=im)
        tw = self._font.measure(self.text)
        isz = S(18)
        ic = icon(self.icon_name, isz, fg, "bold") if self.icon_name else None
        gap = S(8) if ic else 0
        total = tw + (isz + gap if ic else 0)
        cx = self.w / 2 + (1 if self._press else 0)
        cy = self.h / 2 + (1 if self._press else 0)
        left = cx - total / 2
        if ic and not self.icon_right:
            self.coords(self._ic_item, left + isz / 2, cy)
            self.coords(self._tx_item, left + isz + gap + tw / 2, cy)
        elif ic and self.icon_right:
            self.coords(self._tx_item, left + tw / 2, cy)
            self.coords(self._ic_item, left + tw + gap + isz / 2, cy)
        else:
            self.coords(self._tx_item, cx, cy)
        self.itemconfig(self._tx_item, fill=fg, text=self.text)
        self.itemconfig(self._ic_item, image=ic if ic else "")
        self.configure(cursor="hand2" if self._enabled else "arrow")

    def _set_target(self, v):
        self._target = v if self._enabled else 0.0
        if not self._anim:
            self._anim = True
            self._step()

    def _step(self):
        d = self._target - self._t
        if abs(d) < 0.05:
            self._t = self._target
            self._anim = False
        else:
            self._t += d * 0.35
        try:
            self._render()
            if self._anim:
                self.after(16, self._step)
        except tk.TclError:
            pass

    def _on_press(self, _e):
        if self._enabled:
            self._press = True
            self._render()

    def _on_release(self, e):
        was = self._press
        self._press = False
        self._render()
        if was and self._enabled and 0 <= e.x <= self.w and 0 <= e.y <= self.h:
            if self.command:
                self.command()

    def set_enabled(self, en: bool):
        self._enabled = en
        if not en:
            self._t = self._target = 0.0
        self._render()

    def set_text(self, text):
        self.text = text
        self._render()


# -------------------------------------------------------------- karta zgody -
class CheckCard(tk.Canvas):
    def __init__(self, parent, text, link_text, on_link, on_change, w=470, h=64, bg=BG_RIGHT):
        super().__init__(parent, width=S(w), height=S(h), bg=bg, highlightthickness=0, bd=0)
        self.w, self.h = S(w), S(h)
        self.checked = False
        self.on_change = on_change
        self.on_link = on_link
        self._p = 0.0           # postęp animacji 0..1
        self._hover = 0.0
        self._anim = False
        self._link_hover = False
        self._bg_item = self.create_image(0, 0, anchor="nw")
        self._box_item = self.create_image(S(34), self.h / 2, anchor="center")
        self._tx = self.create_text(S(66), self.h / 2 - S(9), text=text, anchor="w",
                                    font=(FONT_SB, 11), fill=TEXT)
        self._link_font = tkfont.Font(family=FONT, size=9)
        self._lk = self.create_text(S(66), self.h / 2 + S(11), text=link_text, anchor="w",
                                    font=self._link_font, fill=CYAN)
        self._lk_ic = self.create_image(0, self.h / 2 + S(11), anchor="w")
        self._place_link_icon(link_text)
        self.bind("<Button-1>", self._click)
        self.bind("<Motion>", self._motion)
        self.bind("<Leave>", lambda e: (self._set_link_hover(False), self._hover_to(0.0)))
        self.bind("<Enter>", lambda e: self._hover_to(1.0))
        self._render()

    def _place_link_icon(self, text):
        tw = self._link_font.measure(text)
        self._link_bbox = (S(66), self.h / 2 + S(2), S(66) + tw + S(24), self.h / 2 + S(20))
        self.coords(self._lk_ic, S(66) + tw + S(6), self.h / 2 + S(11))
        self.itemconfig(self._lk_ic, image=icon("arrow-square-out", S(14), CYAN, "bold"))

    def _in_link(self, x, y):
        x1, y1, x2, y2 = self._link_bbox
        return x1 <= x <= x2 and y1 <= y <= y2

    def _motion(self, e):
        self._set_link_hover(self._in_link(e.x, e.y))

    def _set_link_hover(self, v):
        if v != self._link_hover:
            self._link_hover = v
            self.itemconfig(self._lk, fill="#7dd3fc" if v else CYAN)
            self._link_font.configure(underline=v)
            self.configure(cursor="hand2")

    def _click(self, e):
        if self._in_link(e.x, e.y):
            self.on_link()
            return
        self.toggle()

    def toggle(self):
        self.checked = not self.checked
        self.on_change()
        self._animate()

    def _hover_to(self, v):
        self._hover = v
        self._render()

    def _animate(self):
        if self._anim:
            return
        self._anim = True
        self._anim_step()

    def _anim_step(self):
        target = 1.0 if self.checked else 0.0
        d = target - self._p
        if abs(d) < 0.04:
            self._p = target
            self._anim = False
        else:
            self._p += max(-0.16, min(0.16, d))
        try:
            self._render()
            if self._anim:
                self.after(16, self._anim_step)
        except tk.TclError:
            pass

    def _box(self, p):
        size = S(26)
        key = ("box", size, round(p, 2))
        if key in _img_cache:
            return _img_cache[key]
        ss = 4
        big = Image.new("RGBA", (size * ss, size * ss), (0, 0, 0, 0))
        d = ImageDraw.Draw(big)
        fill = lerp_hex(CARD, ACCENT, ease_out(p))
        outline = lerp_hex("#3a4768", ACCENT, p)
        d.rounded_rectangle([ss, ss, size * ss - ss - 1, size * ss - ss - 1], 7 * ss * size / 26,
                            fill=fill, outline=outline, width=int(2 * ss))
        if p > 0.15:
            tp = min(1.0, (p - 0.15) / 0.85)
            pts = [(0.27, 0.52), (0.44, 0.69), (0.74, 0.34)]
            P = [(x * size * ss, y * size * ss) for x, y in pts]
            seg1 = math.dist(P[0], P[1])
            seg2 = math.dist(P[1], P[2])
            cur = (seg1 + seg2) * ease_out(tp)
            path = [P[0]]
            if cur <= seg1:
                f = cur / seg1
                path.append((P[0][0] + (P[1][0] - P[0][0]) * f, P[0][1] + (P[1][1] - P[0][1]) * f))
            else:
                path.append(P[1])
                f = (cur - seg1) / seg2
                path.append((P[1][0] + (P[2][0] - P[1][0]) * f, P[1][1] + (P[2][1] - P[1][1]) * f))
            d.line(path, fill="#ffffff", width=int(2.6 * ss), joint="curve")
            for q in (path[0], path[-1]):
                r = 1.3 * ss
                d.ellipse([q[0] - r, q[1] - r, q[0] + r, q[1] + r], fill="#ffffff")
        img = tkimg(big.resize((size, size), Image.LANCZOS))
        _img_cache[key] = img
        return img

    def _render(self):
        bg = lerp_hex(CARD, CARD_HOVER, self._hover * 0.8)
        outline = lerp_hex(BORDER, ACCENT, ease_out(self._p))
        self.itemconfig(self._bg_item, image=rrect_img(self.w, self.h, S(14), bg, outline, 1))
        self.itemconfig(self._box_item, image=self._box(self._p))


# ----------------------------------------------------------- karta wyboru ---
class OptionCard(tk.Canvas):
    def __init__(self, parent, title, desc, icon_name, on_select, w=470, h=78, bg=BG_RIGHT,
                 accent=ACCENT):
        super().__init__(parent, width=S(w), height=S(h), bg=bg, highlightthickness=0, bd=0)
        self.w, self.h = S(w), S(h)
        self.selected = False
        self._p = 0.0
        self._hover = 0.0
        self._anim = False
        self.accent = accent
        self.icon_name = icon_name
        self.on_select = on_select
        self._bg_item = self.create_image(0, 0, anchor="nw")
        self._ic_item = self.create_image(S(40), self.h / 2, anchor="center")
        self._dot_x = self.w - S(30)
        self._dot = self.create_image(self._dot_x, self.h / 2, anchor="center")
        # Tekst nie moze wchodzic pod ikone check-circle po prawej: szerokosc
        # opisu konczy sie przed lewa krawedzia ikony (minus margines).
        self._text_x = S(78)
        dot_left = self._dot_x - S(11)
        self._text_w = max(S(120), dot_left - S(10) - self._text_x)
        self._title_item = self.create_text(self._text_x, 0, text=title, anchor="nw",
                                            font=(FONT_SB, 11), fill=TEXT)
        self._desc_item = self.create_text(self._text_x, 0, text=desc, anchor="nw",
                                           font=(FONT, 9), fill=MUTED,
                                           justify="left", width=self._text_w)
        self._layout_text()
        self.bind("<Button-1>", lambda e: self.on_select(self))
        self.bind("<Enter>", lambda e: (setattr(self, "_hover", 1.0), self._render()))
        self.bind("<Leave>", lambda e: (setattr(self, "_hover", 0.0), self._render()))
        self.configure(cursor="hand2")
        self._render()

    def _layout_text(self):
        """Ustawia tytul i opis (1-2 linie) pionowo na srodku karty."""
        try:
            tb = self.bbox(self._title_item)
            db = self.bbox(self._desc_item)
        except tk.TclError:
            return
        if not tb or not db:
            return
        title_h = tb[3] - tb[1]
        desc_h = db[3] - db[1]
        gap = S(4)
        total = title_h + gap + desc_h
        y = max(S(6), (self.h - total) / 2)
        self.coords(self._title_item, self._text_x, y)
        self.coords(self._desc_item, self._text_x, y + title_h + gap)

    def set_selected(self, v):
        self.selected = v
        if not self._anim:
            self._anim = True
            self._step()

    def _step(self):
        target = 1.0 if self.selected else 0.0
        d = target - self._p
        if abs(d) < 0.05:
            self._p = target
            self._anim = False
        else:
            self._p += d * 0.3
        try:
            self._render()
            if self._anim:
                self.after(16, self._step)
        except tk.TclError:
            pass

    def _render(self):
        bg = lerp_hex(lerp_hex(CARD, CARD_HOVER, self._hover * 0.8), "#1a1840", self._p)
        outline = lerp_hex(BORDER, self.accent, self._p)
        self.itemconfig(self._bg_item, image=rrect_img(self.w, self.h, S(14), bg, outline, 1))
        self.itemconfig(self._ic_item, image=icon(self.icon_name, S(30),
                                                  lerp_hex(MUTED, self.accent, self._p), "bold"))
        dot = icon("check-circle" if self.selected else "circle", S(22),
                   self.accent if self.selected else "#3a4768", "fill" if self.selected else "regular")
        self.itemconfig(self._dot, image=dot)


# ------------------------------------------------------------ pierścień -----
class Ring(tk.Canvas):
    def __init__(self, parent, size=190, bg=BG_RIGHT):
        super().__init__(parent, width=S(size), height=S(size), bg=bg, highlightthickness=0, bd=0)
        self.size = S(size)
        self.value = 0.0
        self.shown = 0.0
        self._item = self.create_image(self.size / 2, self.size / 2, anchor="center")
        self._pct = self.create_text(self.size / 2, self.size / 2 - S(2), text="0%",
                                     font=(FONT_SB, 26), fill=TEXT)
        self._sub = self.create_text(self.size / 2, self.size / 2 + S(26), text="",
                                     font=(FONT, 9), fill=MUTED)
        self._running = True
        self._loop()

    def set_value(self, v):
        self.value = max(0.0, min(1.0, v))

    def set_sub(self, text):
        self.itemconfig(self._sub, text=text)

    def stop(self):
        self._running = False

    def _draw(self):
        size = self.size
        ss = 2
        big = Image.new("RGBA", (size * ss, size * ss), (0, 0, 0, 0))
        d = ImageDraw.Draw(big)
        pad = S(10) * ss
        w = S(11) * ss
        box = [pad, pad, size * ss - pad, size * ss - pad]
        d.ellipse(box, outline="#1a2540", width=w)
        if self.shown > 0.002:
            end = -90 + 360 * self.shown
            # gradient segmentowy fiolet -> cyan
            n = max(2, int(self.shown * 72))
            for i in range(n):
                a0 = -90 + 360 * self.shown * i / n
                a1 = -90 + 360 * self.shown * (i + 1) / n + 0.8
                c = lerp_hex(ACCENT, CYAN, i / max(1, n - 1))
                d.arc(box, a0, a1, fill=c, width=w)
            # zaokrąglone końce
            rad = (size * ss / 2) - pad - w / 2
            cx = cy = size * ss / 2
            for ang, col in ((-90, ACCENT), (end, lerp_hex(ACCENT, CYAN, 1.0))):
                x = cx + rad * math.cos(math.radians(ang))
                y = cy + rad * math.sin(math.radians(ang))
                d.ellipse([x - w / 2, y - w / 2, x + w / 2, y + w / 2], fill=col)
        img = tkimg(big.resize((size, size), Image.LANCZOS))
        self.itemconfig(self._item, image=img)

    def _loop(self):
        if not self._running:
            return
        prev = self.shown
        diff = self.value - self.shown
        if diff > 0:
            self.shown += max(diff * 0.08, 0.0035) if diff > 0.0035 else diff
        self.shown = min(self.shown, self.value)
        try:
            if abs(self.shown - prev) > 0.0005:
                self._draw()
                self.itemconfig(self._pct, text=f"{int(self.shown * 100)}%")
            self.after(50, self._loop)
        except tk.TclError:
            pass


# ------------------------------------------------------------ lista kroków --
class StepList(tk.Canvas):
    def __init__(self, parent, labels, w=300, row_h=44, bg=BG_RIGHT):
        super().__init__(parent, width=S(w), height=S(row_h) * len(labels), bg=bg,
                         highlightthickness=0, bd=0)
        self.rh = S(row_h)
        self.w = S(w)
        self.labels = labels
        self.state = ["pending"] * len(labels)
        self._pop = [1.0] * len(labels)
        self._sp = 0
        self._items = []
        self._spin = spinner_frames(S(22), ACCENT_HI)
        for i, lab in enumerate(labels):
            y = i * self.rh + self.rh / 2
            ic = self.create_image(S(14), y, anchor="center")
            tx = self.create_text(S(40), y, text=lab, anchor="w", font=(FONT, 10), fill=MUTED)
            self._items.append((ic, tx))
        # linia łącząca
        self._render()
        self._running = True
        self._loop()

    def set_state(self, i, st):
        self.state[i] = st
        if st == "done":
            self._pop[i] = 0.0
        self._render()

    def stop(self):
        self._running = False

    def _render(self):
        for i, (ic, tx) in enumerate(self._items):
            st = self.state[i]
            if st == "pending":
                self.itemconfig(ic, image=icon("circle", S(22), "#33405f", "regular"))
                self.itemconfig(tx, fill=MUTED, font=(FONT, 10))
            elif st == "active":
                self.itemconfig(ic, image=self._spin[self._sp % len(self._spin)] if self._spin else "")
                self.itemconfig(tx, fill=TEXT, font=(FONT_SB, 10))
            else:
                p = self._pop[i]
                sz = int(S(22) * (0.6 + 0.4 * ease_out(min(1, p))) + (S(4) * math.sin(min(1, p) * math.pi)))
                self.itemconfig(ic, image=icon("check-circle", max(S(12), sz), GREEN, "fill"))
                self.itemconfig(tx, fill=TEXT2, font=(FONT, 10))

    def _loop(self):
        if not self._running:
            return
        self._sp += 1
        for i in range(len(self._pop)):
            if self._pop[i] < 1.0:
                self._pop[i] = min(1.0, self._pop[i] + 0.1)
        try:
            self._render()
            self.after(45, self._loop)
        except tk.TclError:
            pass
