"""Pozycja popupow na ekranie: zapisany punkt (fx, fy) + szybkie przesuwanie.

Wspolne ustawienie jest przechowywane w shared_settings (global_settings.json),
wiec pozycja ustawiona przez rodzica obowiazuje wszystkie popupy na tym PC.
Przeciaganie dziala tylko na biezacej instancji okienka - trwaly zapis odbywa
sie z Panelu Rodzica.
"""

import shared_settings

DEFAULT_FX = 0.5
DEFAULT_FY = 0.9
EDGE_MARGIN = 10


def _clamp01(value, fallback: float) -> float:
    try:
        value = float(value)
    except (TypeError, ValueError):
        return fallback
    if value != value:  # NaN
        return fallback
    return max(0.0, min(1.0, value))


def screen_xy(sw: int, sh: int, w: int, h: int, pos=None):
    """Zamienia srodek popupu (fx*sw, fy*sh) na lewy gorny rog (x, y).

    Popup jest przycinany do ekranu z niewielkim marginesem, zeby nigdy nie
    wystawal poza widoczny obszar niezaleznie od rozmiaru okienka.
    """
    if not isinstance(pos, dict):
        try:
            pos = shared_settings.get_popup_position()
        except Exception:
            pos = {"fx": DEFAULT_FX, "fy": DEFAULT_FY}
    fx = _clamp01(pos.get("fx"), DEFAULT_FX)
    fy = _clamp01(pos.get("fy"), DEFAULT_FY)

    sw = max(1, int(sw or 1))
    sh = max(1, int(sh or 1))
    w = max(1, int(w or 1))
    h = max(1, int(h or 1))

    max_x = max(0, sw - w)
    max_y = max(0, sh - h)
    x = int(round(fx * sw - w / 2.0))
    y = int(round(fy * sh - h / 2.0))
    lo_x = min(EDGE_MARGIN, max_x)
    hi_x = max(lo_x, max_x - EDGE_MARGIN)
    lo_y = min(EDGE_MARGIN, max_y)
    hi_y = max(lo_y, max_y - EDGE_MARGIN)
    x = max(lo_x, min(x, hi_x))
    y = max(lo_y, min(y, hi_y))
    return x, y


def get_popup_position(sw: int, sh: int, w: int, h: int):
    """(x, y) dla popupu o rozmiarze (w, h) na ekranie (sw, sh)."""
    return screen_xy(sw, sh, w, h)


class PopupDrag:
    """Przeciaganie okna Toplevel za podane widgety (zwykle canvas).

    Przyciski osadzone w popupie nie sa przekazywane w `widgets`, dzieki czemu
    klikanie "+1 min" / "Zatwierdz" dziala normalnie, a przeciaganie odbywa sie
    za tlo popupu.
    """

    def __init__(self, win, widgets, on_move=None, on_start=None, on_end=None):
        self.win = win
        self.on_move = on_move
        self.on_start = on_start
        self.on_end = on_end
        self._active = False
        self._off_x = 0
        self._off_y = 0
        for widget in widgets:
            try:
                widget.bind("<ButtonPress-1>", self._press, add="+")
                widget.bind("<B1-Motion>", self._motion, add="+")
                widget.bind("<ButtonRelease-1>", self._release, add="+")
            except Exception:
                pass

    @property
    def active(self) -> bool:
        return self._active

    def _press(self, event):
        try:
            self.win.update_idletasks()
            self._off_x = int(event.x_root) - int(self.win.winfo_rootx())
            self._off_y = int(event.y_root) - int(self.win.winfo_rooty())
        except Exception:
            self._off_x = 0
            self._off_y = 0
        self._active = True
        try:
            self.win.lift()
        except Exception:
            pass
        if self.on_start:
            try:
                self.on_start()
            except Exception:
                pass

    def _motion(self, event):
        if not self._active:
            return
        try:
            x = int(event.x_root) - self._off_x
            y = int(event.y_root) - self._off_y
            sw = int(self.win.winfo_screenwidth())
            sh = int(self.win.winfo_screenheight())
            w = max(1, int(self.win.winfo_width()))
            h = max(1, int(self.win.winfo_height()))
            x = max(-w + 60, min(x, sw - 60))
            y = max(0, min(y, sh - 30))
            self.win.geometry(f"+{x}+{y}")
        except Exception:
            return
        if self.on_move:
            try:
                self.on_move(x, y)
            except Exception:
                pass

    def _release(self, event):
        if not self._active:
            return
        self._active = False
        if self.on_end:
            try:
                self.on_end()
            except Exception:
                pass
