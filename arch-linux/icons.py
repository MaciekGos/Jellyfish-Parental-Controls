"""Phosphor Icons dla całej aplikacji (zamiast emoji).

Ikony są rysowane z dołączonych czcionek Phosphor (assets/fonts/*.ttf)
przez Pillow, w 4x większej rozdzielczości i zmniejszane - dzięki temu:
  * wyglądają tak samo na każdym Windowsie (nie zależą od "Segoe UI Emoji"),
  * mają dowolny kolor (fg) i rozmiar,
  * nie wymagają instalowania czcionki w systemie ani GDI w procesie
    działającym na tokenie SYSTEM.

Użycie:
    import icons
    img = icons.photo("check-circle", 18, "#22c55e")           # PhotoImage
    lbl = icons.label(parent, "warning", 16, "#ef4444", bg=th.BG)
    lbl = icons.text_label(parent, "x-circle", "Błąd", fg="#ef4444", bg=th.BG)
    icons.pil("lock", 64, "#fff")                              # PIL.Image (RGBA)

Nazwy to nazwy z https://phosphoricons.com (np. "house", "clock-countdown").
Wagi: "regular" (domyślna), "bold", "fill".
"""
import json
import os

import tkinter as tk

import paths

FONTS_DIR = os.path.join(paths.ASSETS_DIR, "fonts")
_WEIGHT_FILES = {
    "regular": "Phosphor.ttf",
    "bold": "Phosphor-Bold.ttf",
    "fill": "Phosphor-Fill.ttf",
}
_SS = 4  # supersampling

_map = None
_fonts = {}
_pil_cache = {}
_photo_cache = {}


def _load_map():
    global _map
    if _map is None:
        try:
            with open(os.path.join(FONTS_DIR, "phosphor_map.json"), encoding="utf-8") as f:
                _map = json.load(f)
        except Exception:
            _map = {}
    return _map


def _font(weight, px):
    key = (weight, px)
    if key not in _fonts:
        from PIL import ImageFont
        fname = _WEIGHT_FILES.get(weight, _WEIGHT_FILES["regular"])
        _fonts[key] = ImageFont.truetype(os.path.join(FONTS_DIR, fname), px)
    return _fonts[key]


def available(name: str) -> bool:
    return name in _load_map()


def pil(name: str, size: int = 20, color: str = "#ffffff", weight: str = "regular"):
    """Zwraca obraz PIL (RGBA, size x size) z ikoną albo None."""
    key = (name, size, color, weight)
    if key in _pil_cache:
        return _pil_cache[key]
    cp = _load_map().get(name)
    if cp is None:
        return None
    try:
        from PIL import Image, ImageDraw
        big = size * _SS
        font = _font(weight, big)
        img = Image.new("RGBA", (big, big), (0, 0, 0, 0))
        ImageDraw.Draw(img).text((big / 2, big / 2), chr(cp), font=font,
                                 fill=color, anchor="mm")
        img = img.resize((size, size), Image.LANCZOS)
    except Exception:
        return None
    _pil_cache[key] = img
    return img


def photo(name: str, size: int = 20, color: str = "#ffffff", weight: str = "regular"):
    """PhotoImage z ikoną (zbuforowany) albo None, gdy nie da się narysować."""
    key = (name, size, color, weight)
    if key in _photo_cache:
        return _photo_cache[key]
    img = pil(name, size, color, weight)
    if img is None:
        return None
    try:
        from PIL import ImageTk
        ph = ImageTk.PhotoImage(img)
    except Exception:
        return None
    _photo_cache[key] = ph
    return ph


def label(parent, name: str, size: int = 18, color: str = "#ffffff",
          weight: str = "regular", bg=None, **kw):
    """Label z samą ikoną."""
    ph = photo(name, size, color, weight)
    if bg is not None:
        kw["bg"] = bg
    if ph is None:
        return tk.Label(parent, text="", **kw)
    lbl = tk.Label(parent, image=ph, **kw)
    lbl.image = ph
    return lbl


def set_icon(lbl, name: str, size: int = 18, color: str = "#ffffff",
             weight: str = "regular", text=None):
    """Zmienia ikonę istniejącego Label-a (np. po kliknięciu / hover)."""
    ph = photo(name, size, color, weight)
    cfg = {}
    if ph is not None:
        cfg["image"] = ph
    if text is not None:
        cfg["text"] = text
    lbl.config(**cfg)
    lbl.image = ph
    return lbl


def text_label(parent, name: str, text: str, size: int = 16, fg: str = "#ffffff",
               weight: str = "regular", icon_color=None, gap: int = 6, **kw):
    """Label: ikona + tekst (ikona w kolorze fg, o ile nie podano icon_color)."""
    ph = photo(name, size, icon_color or fg, weight)
    kw.setdefault("fg", fg)
    if ph is None:
        return tk.Label(parent, text=text, **kw)
    lbl = tk.Label(parent, image=ph, text=(" " * max(1, gap // 3)) + text,
                   compound="left", **kw)
    lbl.image = ph
    return lbl


def set_text(lbl, name: str, text: str, size: int = 16, color: str = "#ffffff",
             weight: str = "regular", **cfg):
    """Ustawia w istniejącym Label-u ikonę + tekst (np. status/spinner)."""
    ph = photo(name, size, color, weight) if name else None
    if ph is not None:
        lbl.config(image=ph, text=" " + text, compound="left", fg=color, **cfg)
        lbl.image = ph
        lbl._icon_text = True
    else:
        lbl._icon_text = False
        lbl.config(image="", text=text, fg=color, **cfg)
        lbl.image = None
    return lbl


def clear(lbl):
    lbl._icon_text = False
    lbl.config(image="")
    lbl.image = None


_spin_cache = {}


def spinner_frames(size: int = 16, color: str = "#64748b", n: int = 12):
    """Klatki obracającego się Phosphor 'circle-notch' (lista PhotoImage)."""
    key = (size, color, n)
    if key in _spin_cache:
        return _spin_cache[key]
    base = pil("circle-notch", size * 2, color, "bold")
    frames = []
    if base is not None:
        from PIL import Image, ImageTk
        for i in range(n):
            im = base.rotate(-360.0 * i / n, resample=Image.BICUBIC)
            im = im.resize((size, size), Image.LANCZOS)
            try:
                frames.append(ImageTk.PhotoImage(im))
            except Exception:
                return []
    _spin_cache[key] = frames
    return frames


# ---------------------------------------------------------------------------
# Label z ikoną+tekstem (ustawiony przez set_text) bywa później "czyszczony"
# przez zwykłe  lbl.config(text="")  albo  lbl.config(text="nowy komunikat").
# Bez tej poprawki ikona zostałaby na ekranie. Gdy ktoś ustawia sam tekst,
# zdejmujemy obrazek (ikona wraca tylko przez icons.set_text).
# ---------------------------------------------------------------------------
_orig_label_configure = tk.Label.configure


def _label_configure(self, cnf=None, **kw):
    if (getattr(self, "_icon_text", False) and "text" in kw and "image" not in kw
            and cnf is None):
        kw["image"] = ""
        self._icon_text = False
    return _orig_label_configure(self, cnf, **kw)


tk.Label.configure = _label_configure
tk.Label.config = _label_configure
