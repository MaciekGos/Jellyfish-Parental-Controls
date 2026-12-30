import os
import tkinter as tk

import paths

ASSETS_DIR = paths.ASSETS_DIR
ICONS_DIR = paths.ICONS_DIR
LOGO_PATH = os.path.join(ASSETS_DIR, "logo.png")
ICON_PATH = os.path.join(ASSETS_DIR, "icon.ico")

_photo_cache = {}

# ---------------------------------------------------------------------------
# System ikon Panelu Rodzica - każda ikona użyta w panelu (nawigacja, karty,
# wiersze ustawień, przyciski) ma tu swój klucz. Domyślnie jest to ikona
# Phosphor (patrz icons.py). Jeśli w assets/icons/ leży plik <klucz>.png,
# on ma pierwszeństwo (własna ikona użytkownika).
# ---------------------------------------------------------------------------
ICON_DEFAULTS = {
    "nav_panel": "house",
    "children": "baby",
    "nav_facts": "lightbulb",
    "nav_devices": "device-mobile",
    "family": "users-three",
    "clock": "clock",
    "calendar": "calendar-blank",
    "language": "globe",
    "lock": "lock",
    "device": "desktop",
    "warning": "warning",
    "remove": "x",
    "rename": "pencil-simple",
    "refresh": "arrow-clockwise",
    "add": "plus",
    "lock_open": "lock-open",
    "check": "check-circle",
    "error": "x-circle",
    "copy": "clipboard",
    "user": "user",
    "skip": "skip-forward",
    "hourglass": "hourglass-medium",
    "bell": "bell-ringing",
    "power": "power",
    "moon": "moon",
    "restart": "arrow-counter-clockwise",
    "pause": "pause",
    "timer": "timer",
    "bulb": "lightbulb",
    "chevron_up": "caret-up",
    "chevron_down": "caret-down",
}

_icon_photo_cache = {}


def icon_path(key: str) -> str:
    return os.path.join(ICONS_DIR, f"{key}.png")


def has_custom_icon(key: str) -> bool:
    return os.path.exists(icon_path(key))


def _default_color():
    try:
        from theme import Theme
        return Theme().TEXT2
    except Exception:
        return "#64748b"


def get_icon_photo(key: str, size: int = 20, color: str = None, weight: str = "regular"):
    """PhotoImage ikony: własny plik assets/icons/<key>.png (jeśli jest),
    w przeciwnym razie ikona Phosphor w kolorze `color`. None gdy się nie
    da narysować (wywołujący pokazuje wtedy sam tekst)."""
    color = color or _default_color()
    cache_key = (key, size, color, weight)
    if cache_key in _icon_photo_cache:
        return _icon_photo_cache[cache_key]

    photo = None
    path = icon_path(key)
    if os.path.exists(path):
        try:
            from PIL import Image, ImageTk
            img = Image.open(path).convert("RGBA").resize((size, size), Image.LANCZOS)
            photo = ImageTk.PhotoImage(img)
        except Exception:
            photo = None
    if photo is None:
        import icons
        photo = icons.photo(ICON_DEFAULTS.get(key, key), size, color, weight)
    if photo is None:
        return None
    _icon_photo_cache[cache_key] = photo
    return photo


def make_icon_label(parent, key: str, text: str, icon_size: int = 16, **kwargs):
    """Label łączący ikonę z tekstem. Kolor ikony = fg etykiety."""
    color = kwargs.get("fg") or kwargs.get("foreground")
    photo = get_icon_photo(key, icon_size, color)
    if photo is not None:
        lbl = tk.Label(parent, image=photo, text="  " + text, compound="left", **kwargs)
        lbl.image = photo
        lbl._icon_key = key
        lbl._icon_size = icon_size
        return lbl
    return tk.Label(parent, text=text, **kwargs)


def recolor_icon(lbl, color: str):
    """Przemalowuje ikonę w Label-u z make_icon_label na nowy kolor."""
    key = getattr(lbl, "_icon_key", None)
    if not key:
        return
    photo = get_icon_photo(key, getattr(lbl, "_icon_size", 16), color)
    if photo is not None:
        lbl.configure(image=photo)
        lbl.image = photo


def get_icon_widget(parent, key: str, bg, size: int = 16, font_size: int = 12, fg: str = None):
    """Label z samą ikoną (Phosphor albo własny plik)."""
    photo = get_icon_photo(key, size, fg)
    if photo is not None:
        lbl = tk.Label(parent, image=photo, bg=bg)
        lbl.image = photo
        lbl._icon_key = key
        lbl._icon_size = size
        return lbl
    return tk.Label(parent, text="•", bg=bg, font=("Segoe UI", font_size))


def has_custom_logo() -> bool:
    return os.path.exists(LOGO_PATH)

def set_custom_logo(src_path: str) -> bool:
    try:
        from PIL import Image
        os.makedirs(ASSETS_DIR, exist_ok=True)
        img = Image.open(src_path).convert("RGBA")
        img.save(LOGO_PATH, "PNG")
        _photo_cache.clear()
        return True
    except Exception:
        return False

def remove_custom_logo():
    if os.path.exists(LOGO_PATH):
        try:
            os.remove(LOGO_PATH)
        except Exception:
            pass
    _photo_cache.clear()

def _invert_rgba(img):
    """Odwraca kolory (RGB), zachowuje przezroczystość - ciemne logo -> białe."""
    from PIL import ImageOps, Image
    r, g, b, a = img.split()
    rgb = ImageOps.invert(Image.merge("RGB", (r, g, b)))
    r, g, b = rgb.split()
    return Image.merge("RGBA", (r, g, b, a))


def _has_white_outline(img):
    """Czy logo ma już białą obwódkę wypaloną w pliku?

    Taka obwódka sama zapewnia widoczność na ciemnym tle, więc nie wolno
    odwracać kolorów (invert zrobiłby z białej obwódki czarną)."""
    try:
        opaque = 0
        white = 0
        for r, g, b, a in img.convert("RGBA").getdata():
            if a > 200:
                opaque += 1
                if r > 190 and g > 190 and b > 190:
                    white += 1
        # Przy małych rozmiarach antyaliasing zmniejsza jasność obwódki,
        # dlatego próg jest niski (ok. 5% nieprzezroczystych pikseli).
        return opaque > 0 and white >= max(1, opaque // 20)
    except Exception:
        return False


def get_logo_photo(size=64, invert=False):
    cache_key = (size, bool(invert))
    if cache_key in _photo_cache:
        return _photo_cache[cache_key]
    try:
        from PIL import Image, ImageTk
    except Exception:
        return None

    img = None
    if os.path.exists(LOGO_PATH):
        try:
            img = Image.open(LOGO_PATH).convert("RGBA").resize((size, size), Image.LANCZOS)
        except Exception:
            img = None
    if img is None and os.path.exists(ICON_PATH):
        try:
            img = Image.open(ICON_PATH).convert("RGBA").resize((size, size), Image.LANCZOS)
        except Exception:
            img = None
    if img is None:
        return None

    if invert and not _has_white_outline(img):
        img = _invert_rgba(img)
    photo = ImageTk.PhotoImage(img)
    _photo_cache[cache_key] = photo
    return photo

def apply_window_icon(win):
    photo = get_logo_photo(64)
    if photo is not None:
        try:
            win.iconphoto(True, photo)
            return
        except Exception:
            pass
    if os.path.exists(ICON_PATH):
        try:
            win.iconbitmap(ICON_PATH)
        except Exception:
            pass

def get_logo_widget(parent, bg, size=28, dark=None):
    """Logo; w trybie ciemnym z odwróconymi kolorami (białe na ciemnym tle)."""
    if dark is None:
        try:
            from theme import Theme
            dark = Theme().dark
        except Exception:
            dark = False
    photo = get_logo_photo(size, invert=dark)
    if photo is not None:
        lbl = tk.Label(parent, image=photo, bg=bg)
        lbl.image = photo
        return lbl
    import icons
    ph = icons.photo("fish-simple", size, "#38bdf8", "fill")
    if ph is not None:
        lbl = tk.Label(parent, image=ph, bg=bg)
        lbl.image = ph
        return lbl
    return tk.Label(parent, text="JF", bg=bg, fg="#38bdf8", font=("Segoe UI", max(8, size // 2), "bold"))
