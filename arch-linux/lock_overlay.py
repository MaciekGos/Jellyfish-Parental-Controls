
import tkinter as tk
import ctypes
import json
import os
import re
import shutil
import sys
import subprocess
import threading
import time
import random

try:
    from ctypes import wintypes
except Exception:  # Linux/macOS: ctypes.wintypes nie istnieje
    wintypes = None
import paths
import tk_manager
import lang
import icons
import kiosk_block

try:
    from PIL import Image, ImageFilter, ImageDraw, ImageTk, ImageGrab
    PIL_OK = True
except Exception:
    PIL_OK = False

def _round_widget(widget, radius=8, bg=None):
    """Zaokrągla rogi zwykłego Entry/Frame nakładkami-canvasami.

    Tk nie zna promienia, więc w każdym rogu kładziemy mini-canvas, który
    zamalowuje tło rodzica i rysuje ćwiartkę koła w kolorze wnętrza. Krawędzie
    (1 px) są dorysowywane, żeby pole nadal miało delikatną ramkę.
    """
    try:
        fill = widget.cget("bg")
    except Exception:
        return []
    if bg is None:
        try:
            bg = widget.master.cget("bg")
        except Exception:
            bg = fill
    try:
        has_border = int(widget.cget("highlightthickness") or 0) > 0
    except Exception:
        has_border = False
    border = str(widget.cget("highlightbackground")) if has_border else ""
    if has_border:
        try:
            widget.configure(highlightthickness=0)
        except Exception:
            pass

    r = max(3, int(radius))
    # Tk Button rysuje dzieci o 1 px w głąb siebie (wewnętrzny obrys), więc
    # nakładki rogów trzeba wysunąć o 1 px - inaczej wokół zaokrąglonego
    # przycisku (np. „Wznów” na ekranie pauzy) zostaje pasek tła i ciemny róg.
    try:
        is_button = widget.winfo_class() in ("Button", "TButton")
    except Exception:
        is_button = False
    off = 1 if is_button else 0
    corners = []
    edges = []
    if has_border:
        for _ in range(4):
            edge = tk.Frame(widget, bg=border, bd=0, highlightthickness=0)
            edge.place(x=0, y=0, width=1, height=1)
            edges.append(edge)

    try:
        from PIL import Image, ImageDraw, ImageTk
    except Exception:
        Image = None
    scale = 4
    big = 2 * r * scale
    def _tk_to_rgba(color):
        try:
            rr, gg, bb = widget.winfo_rgb(color)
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
    if Image is not None:
        base_img = Image.new("RGBA", (big, big), bg_rgba)
        dd = ImageDraw.Draw(base_img)
        dd.ellipse([0, 0, big - 1, big - 1], fill=fill_rgba)
        if has_border and border_rgba is not None:
            dd.ellipse([0, 0, big - 1, big - 1], outline=border_rgba,
                       width=scale)
        half = r * scale
        boxes = ((0, 0, half, half), (half, 0, big, half),
                 (0, half, half, big), (half, half, big, big))
        for idx, anchor in enumerate(("nw", "ne", "sw", "se")):
            qimg = base_img.crop(boxes[idx])
            small = qimg.resize((r, r), Image.LANCZOS)
            photo = ImageTk.PhotoImage(small)
            cv = tk.Canvas(widget, width=r, height=r, bg=bg,
                           highlightthickness=0, bd=0)
            cv.create_image(0, 0, image=photo, anchor="nw")
            cv._corner_photo = photo
            if anchor == "nw":
                cv.place(x=-off, y=-off, anchor="nw")
            elif anchor == "ne":
                cv.place(relx=1.0, x=off, y=-off, anchor="ne")
            elif anchor == "sw":
                cv.place(x=-off, rely=1.0, y=off, anchor="sw")
            else:
                cv.place(relx=1.0, rely=1.0, x=off, y=off, anchor="se")
            corners.append(cv)
    else:
        specs = (("nw", (0, 0, 2 * r, 2 * r), 90),
                 ("ne", (-r, 0, r, 2 * r), 0),
                 ("sw", (0, -r, 2 * r, r), 180),
                 ("se", (-r, -r, r, r), 270))
        for anchor, bbox, start in specs:
            cv = tk.Canvas(widget, width=r, height=r, bg=bg,
                           highlightthickness=0, bd=0)
            cv.create_arc(*bbox, start=start, extent=90, style="pieslice",
                          fill=fill, outline=fill)
            if has_border:
                cv.create_arc(*bbox, start=start, extent=90, style="arc",
                              outline=border, width=1)
            if anchor == "nw":
                cv.place(x=-off, y=-off, anchor="nw")
            elif anchor == "ne":
                cv.place(relx=1.0, x=off, y=-off, anchor="ne")
            elif anchor == "sw":
                cv.place(x=-off, rely=1.0, y=off, anchor="sw")
            else:
                cv.place(relx=1.0, rely=1.0, x=off, y=off, anchor="se")
            corners.append(cv)

    def _layout(event=None):
        try:
            w = widget.winfo_width()
            h = widget.winfo_height()
        except Exception:
            return
        if edges:
            top, bottom, left, right = edges
            top.place_configure(x=-off, y=-off, width=w + 2 * off, height=1)
            bottom.place_configure(x=-off, y=h - 1 + off,
                                   width=w + 2 * off, height=1)
            left.place_configure(x=-off, y=-off, width=1, height=h + 2 * off)
            right.place_configure(x=w - 1 + off, y=-off, width=1,
                                  height=h + 2 * off)
            for edge in edges:
                tk.Misc.lift(edge)
        for cv in corners:
            tk.Misc.lift(cv)

    widget.bind("<Configure>", _layout, add="+")
    widget.bind("<Map>", _layout, add="+")
    try:
        widget.after_idle(_layout)
        widget.after(80, _layout)
    except Exception:
        pass
    return corners


def _rounded_rect_points(x1, y1, x2, y2, r):
    return [
        x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
        x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
        x1, y2, x1, y2 - r, x1, y1 + r, x1, y1,
    ]


def _speech_bubble_points(w, h, r, tail_x, tail_w=16, tail_h=12):
    """Punkty wielokąta 'dymka' (jak w komiksie) o wymiarach w x h,
    zaokrąglonych rogach r, z trójkątnym 'ogonkiem' u dołu wskazującym w
    dol na wspolrzedna x=tail_x (wzgledem lewej krawedzi dymka) - uzywane
    do wskazania konkretnej ikonki (meduzki) pod dymkiem z ciekawostka."""
    tail_left = max(r + 4, tail_x - tail_w / 2)
    tail_right = min(w - r - 4, tail_x + tail_w / 2)
    pts = [
        r, 0, w - r, 0, w, 0, w, r,
        w, h - r, w, h,
    ]
    pts += [tail_right, h, tail_x, h + tail_h, tail_left, h]
    pts += [
        r, h, 0, h, 0, h - r,
        0, r, 0, 0, r, 0,
    ]
    return pts


def _load_image_file(path):
    """Wczytuje PNG zrzutu i odrzuca uszkodzone/puste pliki."""
    try:
        from PIL import Image
        img = Image.open(path)
        img.load()
        if img.width < 64 or img.height < 64:
            return None
        return img.convert("RGB")
    except Exception:
        return None


def _capture_log(detail):
    """Zapisuje przebieg zrzutu ekranu do app_debug.log.

    Bez tego nie da się ustalić, DLACZEGO tło blokady/pauzy jest gradientem:
    wszystkie błędy narzędzi (spectacle/grim/...) lądowały w stderr, którego
    aplikacja okienkowa nigdy nie pokazuje.
    """
    try:
        import debug_log
        debug_log.log("screenshot", detail=str(detail))
    except Exception:
        pass


def _screenshot_commands(path):
    """Narzędzia zrzutu pulpitu w kolejności sensownej dla sesji.

    Na KDE (Wayland i X11) jedynym narzędziem, które naprawdę widzi cały
    pulpit, jest Spectacle - KWin nie udostępnia zrzutu przez wlr-screencopy
    (grim) ani przez X11 (scrot/import widzą tylko XWayland, czyli czarny
    obraz). Dla bezpieczeństwa obsługujemy też `kgrim` (zamiennik grima dla
    KWin), a dopiero potem pozostałe pulpity.
    """
    kde = False
    try:
        import kwin_kiosk
        kde = kwin_kiosk.is_kde_session()
    except Exception:
        kde = False
    desktop = (os.environ.get("XDG_CURRENT_DESKTOP") or "").upper()
    if "KDE" in desktop or "PLASMA" in desktop:
        kde = True

    kde_cmds = (
        ("Spectacle (KDE)", ["spectacle", "-b", "-n", "-f", "-o", path]),
        # Starsze Spectacle nie zna -n (--nonotify) i kończy się błędem
        # argumentu - wtedy działa wariant bez niego.
        ("Spectacle (KDE, bez -n)", ["spectacle", "-b", "-f", "-o", path]),
        ("Spectacle (KDE, --output)", ["spectacle", "--background",
                                       "--nonotify", "--fullscreen",
                                       "--output", path]),
        ("kgrim (KWin)", ["kgrim", "-o", path]),
    )
    other = (
        ("grim (wlroots)", ["grim", path]),
        ("gnome-screenshot (GNOME)", ["gnome-screenshot", "-f", path]),
        ("scrot (X11)", ["scrot", "-o", path]),
        ("ImageMagick import (X11)", ["import", "-window", "root", path]),
    )
    return (kde_cmds + other) if kde else (other + kde_cmds)


def _screenshot_env():
    """Środowisko dla narzędzi zrzutu z uzupełnionym WAYLAND_DISPLAY.

    Proces uruchomiony przez rootowy watchdog (start bezpośredni) dostaje
    tylko DISPLAY=:0 i XDG_RUNTIME_DIR - bez WAYLAND_DISPLAY. Wtedy `grim`
    nie łączy się z Wayfire i zrzut się nie udaje, a `mss` widzi przez X11
    tylko czarny XWayland. Gdy zmiennej brak, szukamy gniazda
    wayland-* w katalogu XDG_RUNTIME_DIR (to samo, co robi run_linux.sh).
    """
    env = os.environ.copy()
    runtime = env.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    env.setdefault("XDG_RUNTIME_DIR", runtime)
    if not env.get("WAYLAND_DISPLAY"):
        try:
            for name in sorted(os.listdir(runtime)):
                if name.startswith("wayland-") and not name.endswith(".lock"):
                    env["WAYLAND_DISPLAY"] = name
                    break
        except Exception:
            pass
    return env


def _linux_desktop_screenshot():
    """Zrzut całego pulpitu na Linuxie (X11 i Wayland).

    Kolejność jest istotna: najpierw natywne narzędzia pulpitu (Spectacle na
    KDE korzysta z KWin, kgrim na KWin, grim na wlroots, gnome-screenshot na
    GNOME), a dopiero na końcu X11/imagemagick. Wcześniejsza wersja próbowała
    wyłącznie `spectacle`; gdy go nie było (albo KWin odrzucił zrzut),
    zostawał `mss` widzący na Waylandzie tylko XWayland - czyli czarny
    obraz. Efektem było „tło wodne” zamiast rozmytego pulpitu.

    Każdy wynik jest sprawdzany: plik musi się otworzyć i nie być jednolitą
    czernią, inaczej próbujemy następne narzędzie. Dzięki temu nie
    zapisujemy do tła blokady pustego zrzutu.
    """
    import tempfile
    import time as _time

    tmpdir = tempfile.mkdtemp(prefix="jellyfish-lock-")
    path = os.path.join(tmpdir, "screenshot.png")
    tried = []
    # Twardy budżet: ekran blokady ma się pokazać NATYCHMIAST, a zrzut jest
    # tylko ozdobą. Bez limitu łańcuch narzędzi (każde z własnym timeoutem)
    # potrafił trzymać blokadę niewidoczną kilkanaście sekund.
    deadline = _time.monotonic() + 6.0
    try:
        for label, cmd in _screenshot_commands(path):
            if not shutil.which(cmd[0]):
                tried.append(f"{label}: brak narzedzia")
                continue
            left = deadline - _time.monotonic()
            if left <= 0.5:
                tried.append(f"{label}: pominieto (budzet czasu)")
                continue
            try:
                os.unlink(path)
            except Exception:
                pass
            try:
                # `check=False`: niektóre narzędzia zwracają niezerowy kod
                # mimo zapisania poprawnego pliku. I tak walidujemy obrazek.
                result = subprocess.run(
                    cmd, timeout=min(8.0, left), stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE, text=True, errors="replace",
                    env=_screenshot_env(),
                )
                err = (result.stderr or "").strip()
                rc = result.returncode
            except Exception as e:
                tried.append(f"{label}: blad uruchomienia ({e})")
                continue
            if not os.path.exists(path):
                tried.append(f"{label}: brak pliku (rc={rc}) "
                             f"{err[:200]}".strip())
                continue
            img = _load_image_file(path)
            if img is None:
                tried.append(f"{label}: niepoprawny obraz (rc={rc})")
                continue
            if _is_blank_screenshot(img):
                tried.append(f"{label}: pusty/czarny obraz "
                             "(brak dostepu do pulpitu)")
                continue
            _capture_log(f"zrzut OK: {label} ({img.width}x{img.height})")
            return img
        _capture_log("zadne narzedzie nie zrobilo zrzutu -> "
                     + " | ".join(tried[-6:]))
        if all("brak narzedzia" in t for t in tried):
            # Najczęstsza przyczyna „nie ma tła”: proces startuje z PATH,
            # w którym nie ma narzędzi zrzutu (systemd/menadżer sesji).
            _capture_log("w PATH nie ma narzedzi zrzutu: "
                         + (os.environ.get("PATH") or "<brak>"))
    finally:
        try:
            os.unlink(path)
        except Exception:
            pass
        try:
            os.rmdir(tmpdir)
        except Exception:
            pass
    return None


def _is_blank_screenshot(img):
    """Czy zrzut jest praktycznie jednolity/czarny (zablokowana sesja
    KDE, Wayland bez dostępu do pulpitu)? Wtedy lepiej pokazać awaryjne
    tło wodne niż wielki czarny prostokąt.

    Próg celowo nie jest wysoki: ciemna tapeta to nadal poprawny zrzut i
    nie może zostać podmieniona na tło wodne (wcześniej granica `high <=
    18` potrafiła odrzucić właśnie ciemny pulpit).
    """
    try:
        small = img.convert("L").resize((32, 32))
        low, high = small.getextrema()
        return high <= 10 or (high - low) <= 3
    except Exception:
        return False


def _kde_wallpaper_image():
    """Tapeta pulpitu jako awaryjne tło, gdy zrzut ekranu jest niemożliwy.

    Na KDE Wayland zrzut może się nie udać (brak Spectacle, zablokowane
    D-Bus). Wtedy ekran blokady zostawał z gradientem, choć plik tapety jest
    zwykłym obrazkiem w HOME - a rozmyta tapeta wygląda jak rozmyty pulpit.
    """
    if not PIL_OK:
        return None
    candidates = []
    cfg = os.path.expanduser("~/.config/plasma-org.kde.plasma.desktop-appletsrc")
    try:
        with open(cfg, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if line.startswith("Image=") and "file://" in line:
                    candidates.append(line.split("file://", 1)[1])
    except Exception:
        pass
    # Ostatni wpis to zwykle aktywna tapeta (plazma zapisuje je w kolejności).
    for raw in reversed(candidates):
        path = raw.replace("\\$", "$").strip()
        try:
            from urllib.parse import unquote
            path = unquote(path)
        except Exception:
            pass
        if not path or not os.path.isfile(path):
            continue
        try:
            img = Image.open(path)
            img.load()
            img = img.convert("RGB")
        except Exception:
            continue
        if _is_blank_screenshot(img):
            continue
        _capture_log(f"uzywam tapety jako tla: {path}")
        return img
    return None


def capture_desktop_image():
    """Sam zrzut pulpitu, bez rozmycia (może być kosztowny na Waylandzie)."""
    img = None
    # Przy świeżym starcie (np. tuż po zalogowaniu, zanim KWin zdąży
    # narysować pulpit) pierwsza próba zrzutu bywa pusta/czarna. Ponawiamy
    # ją raz z krótkim oddechem, zanim sięgniemy po tapetę/tło wodne.
    for attempt in range(2):
        try:
            if sys.platform == "win32":
                img = ImageGrab.grab(all_screens=True)
            else:
                img = _linux_desktop_screenshot()
                if img is None:
                    # Awaryjnie X11; na Waylandzie to zwykle nie zadziała.
                    try:
                        import mss
                        with mss.mss() as sct:
                            shot = sct.grab(sct.monitors[0])
                        img = Image.frombytes("RGB", shot.size, shot.bgra,
                                              "raw", "BGRX")
                    except Exception:
                        try:
                            img = ImageGrab.grab()
                        except Exception:
                            img = None
        except Exception:
            img = None
        if img is not None and not _is_blank_screenshot(img):
            break
        if attempt == 0:
            time.sleep(0.25)
            img = None
    if sys.platform != "win32" and (img is None or _is_blank_screenshot(img)):
        # Ostatnia deska ratunku: tapeta pulpitu zamiast gradientu.
        img = _kde_wallpaper_image() or img
    if img is None:
        _capture_log("brak jakiegokolwiek tla (zrzut i tapeta nieudane)")
        return None
    img = img.convert("RGB")
    if _is_blank_screenshot(img):
        _capture_log("zrzut jest jednolity/czarny - tlo wodne")
        return None
    return img


def blur_desktop_image(img, blur_radius=18, darken=0.5):
    """Rozmycie i przyciemnienie zrzutu - osobno, żeby dało się je zrobić
    w tle już po pokazaniu okna blokady."""
    img = img.filter(ImageFilter.GaussianBlur(radius=blur_radius))
    overlay = Image.new("RGB", img.size, (0, 0, 0))
    return Image.blend(img, overlay, darken)


def take_blurred_screenshot(blur_radius=18, darken=0.5):
    try:
        img = capture_desktop_image()
        if img is None:
            return None
        return blur_desktop_image(img, blur_radius, darken)
    except Exception as e:
        print(f"[LockOverlay] Screenshot error: {e}")
        return None


def make_underwater_background(width, height):
    """Awaryjne tło ekranu blokady: rozmyty gradient wody z bąbelkami.

    Używane, gdy nie da się zrobić zrzutu ekranu (zablokowana sesja KDE,
    Wayland bez dostępu do pulpitu). Tanie - powstaje raz na monitor.
    """
    if not PIL_OK:
        return None
    w, h = max(1, int(width)), max(1, int(height))
    # Generujemy w ograniczonej rozdzielczości i skalujemy na koniec -
    # tło jest rozmyte, więc wygląda identycznie, a na 4K/ultrawide nie
    # blokuje pokazania ekranu blokady na kilka sekund.
    rw = min(w, 1400)
    rh = max(1, int(round(h * rw / float(w))))
    try:
        top, bottom = (5, 24, 46), (12, 82, 112)
        img = Image.new("RGB", (rw, rh))
        draw = ImageDraw.Draw(img)
        for y in range(rh):
            t = (y / max(1, rh - 1)) ** 0.85
            draw.line((0, y, rw, y), fill=tuple(
                int(top[i] + (bottom[i] - top[i]) * t) for i in range(3)))

        rnd = random.Random((rw * 73856093) ^ (rh * 19349663))

        glow = Image.new("RGBA", (rw, rh), (0, 0, 0, 0))
        gd = ImageDraw.Draw(glow)
        for _ in range(max(3, min(9, rw // 320))):
            cx, cy = rnd.randrange(rw), rnd.randrange(rh)
            rx = rnd.randint(max(20, rw // 10), max(30, rw // 4))
            ry = rnd.randint(max(20, rh // 10), max(30, rh // 4))
            gd.ellipse((cx - rx, cy - ry, cx + rx, cy + ry),
                       fill=(70, 175, 215, 34))
        glow = glow.filter(ImageFilter.GaussianBlur(max(12, min(rw, rh) // 14)))
        img = Image.alpha_composite(img.convert("RGBA"), glow)

        bubbles = Image.new("RGBA", (rw, rh), (0, 0, 0, 0))
        bd = ImageDraw.Draw(bubbles)
        count = max(24, min(90, (rw * rh) // 70000))
        r_min = max(4, min(rw, rh) // 220)
        r_max = max(r_min + 4, min(rw, rh) // 42)
        for _ in range(count):
            r = rnd.randint(r_min, r_max)
            x = rnd.randint(r, max(r + 1, rw - r))
            y = rnd.randint(r, max(r + 1, rh - r))
            bd.ellipse((x - r, y - r, x + r, y + r),
                       fill=(150, 220, 245, 20),
                       outline=(190, 240, 255, 105),
                       width=max(1, r // 7))
            bd.arc((x - r, y - r, x + r, y + r), 195, 265,
                   fill=(240, 252, 255, 160), width=max(1, r // 6))
            bd.ellipse((x - r * 0.45, y - r * 0.55,
                        x - r * 0.15, y - r * 0.25),
                       fill=(245, 253, 255, 170))
        bubbles = bubbles.filter(ImageFilter.GaussianBlur(0.6))
        img = Image.alpha_composite(img, bubbles).convert("RGB")
        img = img.filter(ImageFilter.GaussianBlur(1.2))
        img = Image.blend(img, Image.new("RGB", (rw, rh), (0, 0, 0)), 0.28)
        if (rw, rh) != (w, h):
            img = img.resize((w, h), Image.BILINEAR)
        return img
    except Exception as e:
        print(f"[LockOverlay] Underwater background error: {e}")
        return None


def _is_wayland_session():
    """Czy pulpitem zarządza kompozytor Wayland?

    XWayland daje aplikacji Tk `DISPLAY`, ale okno nadal jest powierzchnią
    X11 pod KWin. Sam `DISPLAY` nie wystarcza do rozpoznania X11, a same
    zmienne środowiskowe bywają nieobecne przy starcie z autostartu/systemd
    - dlatego decyduje `kwin_kiosk` (dodatkowo sprawdza gniazdo Waylanda).
    """
    if sys.platform == "win32":
        return False
    try:
        import kwin_kiosk
        return bool(kwin_kiosk.is_wayland_session())
    except Exception:
        return (os.environ.get("XDG_SESSION_TYPE", "").strip().lower() == "wayland"
                or bool(os.environ.get("WAYLAND_DISPLAY")))


def _linux_session_id():
    """ID sesji graficznej bieżącego użytkownika (do `loginctl lock-session`)."""
    sid = (os.environ.get("XDG_SESSION_ID") or "").strip()
    if sid:
        return sid
    try:
        result = subprocess.run(
            ["loginctl", "show-user", str(os.getuid()),
             "-p", "Display", "--value"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=3, text=True,
        )
        if result.returncode == 0:
            value = (result.stdout or "").strip().splitlines()
            if value and value[0].strip():
                return value[0].strip()
    except Exception as e:
        print(f"[LockOverlay] Nie udalo sie ustalic sesji: {e}")
    return ""


def _try_lock_command(cmd):
    """Uruchamia komendę blokady i sprawdza, czy NAPRAWDĘ się udała.

    Wcześniej wystarczyło samo uruchomienie `loginctl` (Popen), nawet gdy
    proces kończył się błędem - dlatego na Archu przycisk bywał martwy
    i nie było już żadnego fallbacku."""
    try:
        result = subprocess.run(
            cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
            timeout=4,
        )
        if result.returncode == 0:
            return True
        detail = (result.stderr or b"").decode("utf-8", "replace").strip()
        print(f"[LockOverlay] {cmd[0]} nie zablokowal sesji: {detail[:200]}")
    except Exception as e:
        print(f"[LockOverlay] {cmd[0]} error: {e}")
    return False


def _linux_lock_workstation():
    # 1. Bezpośrednio przez D-Bus - na KDE Plasma i GNOME to najbardziej
    #    niezawodna droga (loginctl bywa ignorowany albo kończy się błędem).
    dbus_commands = (
        # --print-reply jest konieczne: bez niego dbus-send kończy się
        # kodem 0 nawet wtedy, gdy usługa w ogóle nie istnieje.
        ["dbus-send", "--session", "--print-reply", "--type=method_call",
         "--dest=org.freedesktop.ScreenSaver", "/ScreenSaver",
         "org.freedesktop.ScreenSaver.Lock"],
        ["dbus-send", "--session", "--print-reply", "--type=method_call",
         "--dest=org.kde.screensaver", "/ScreenSaver",
         "org.freedesktop.ScreenSaver.Lock"],
        ["qdbus6", "org.kde.screensaver", "/ScreenSaver",
         "org.freedesktop.ScreenSaver.Lock"],
        ["qdbus6", "org.freedesktop.ScreenSaver", "/ScreenSaver",
         "org.freedesktop.ScreenSaver.Lock"],
    )
    for cmd in dbus_commands:
        if _try_lock_command(cmd):
            return True

    # 2. systemd-logind, z jawnym ID sesji (bez tego na niektórych
    #    konfiguracjach polecenie nie ma czego zablokować).
    sid = _linux_session_id()
    if sid and _try_lock_command(["loginctl", "lock-session", sid]):
        return True
    # Bez ID / z nieaktualnym ID: spróbuj sesji wywnioskowanej z env,
    # a potem wszystkich sesji bieżącego użytkownika.
    if _try_lock_command(["loginctl", "lock-session"]):
        return True
    if _try_lock_command(["loginctl", "lock-sessions"]):
        return True

    # 3. Ostatnia deska ratunku dla starszych środowisk.
    if _try_lock_command(["xdg-screensaver", "lock"]):
        return True

    print("[LockOverlay] Nie udalo sie zablokowac sesji systemowej")
    return False


def lock_workstation():
    """Blokuje sesję systemową (przycisk na ekranie blokady)."""
    if sys.platform == "win32":
        try:
            ctypes.windll.user32.LockWorkStation()
        except Exception as e:
            print(f"[LockOverlay] LockWorkStation error: {e}")
        return
    # W tle, żeby ewentualne timeouty D-Bus/loginctl nie zamroziły UI.
    threading.Thread(target=_linux_lock_workstation, daemon=True,
                     name="LockWorkstation").start()


def _get_virtual_origin():
    """Lewy górny róg CAŁEGO wirtualnego pulpitu (obejmującego wszystkie
    monitory) - może być ujemny, jeśli jakiś monitor jest ustawiony na
    lewo/powyżej głównego. Potrzebne, żeby poprawnie wyciąć z jednego
    zrzutu ekranu (który obejmuje wszystkie monitory) fragment należący
    do konkretnego monitora."""
    if sys.platform != "win32":
        monitors = _enum_monitors_linux()
        if monitors:
            return (min(m["left"] for m in monitors),
                    min(m["top"] for m in monitors))
        return 0, 0
    try:
        SM_XVIRTUALSCREEN = 76
        SM_YVIRTUALSCREEN = 77
        vx = ctypes.windll.user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
        vy = ctypes.windll.user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
        return vx, vy
    except Exception:
        return 0, 0


def _enum_monitors_linux():
    """KDE/Wayland: kscreen-doctor podaje pozycję i rozmiar każdego
    aktywnego wyjścia. Bez tego Linux widział tylko rozmiar okna Tk (jeden
    ekran), a drugi monitor zostawał odsłonięty.

    Gdy KDE nie ma (GNOME, XFCE, Sway, goły X11), używamy `xrandr --query`,
    które działa także przez XWayland i zwraca wszystkie aktywne wyjścia.
    """
    monitors = []
    try:
        out = subprocess.run(
            ["kscreen-doctor", "-j"], timeout=4,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, check=True,
        ).stdout
        data = json.loads(out)
    except Exception:
        data = None

    if data:
        for o in data.get("outputs", []):
            if not o.get("connected") or not o.get("enabled"):
                continue
            pos = o.get("pos") or {}
            size = o.get("size") or {}
            try:
                left = int(pos.get("x", 0))
                top = int(pos.get("y", 0))
                width = int(size.get("width", 0))
                height = int(size.get("height", 0))
            except Exception:
                continue
            if width <= 0 or height <= 0:
                continue
            monitors.append({
                "key": (left, top, left + width, top + height),
                "left": left, "top": top,
                "right": left + width, "bottom": top + height,
                "primary": bool(o.get("priority") == 1),
                "device": o.get("name") or str(o.get("id")),
            })
        if monitors and not any(m["primary"] for m in monitors):
            monitors[0]["primary"] = True
        return monitors

    return _enum_monitors_xrandr()


def _enum_monitors_xrandr():
    """Fallback: `xrandr --query` (X11 oraz XWayland w KDE/GNOME)."""
    if not os.environ.get("DISPLAY"):
        return []
    try:
        out = subprocess.run(
            ["xrandr", "--query"], timeout=4,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, check=True,
        ).stdout
    except Exception:
        return []

    monitors = []
    pattern = re.compile(
        r"^\s*(\S+)\s+connected\s+(primary\s+)?"
        r"(\d+)x(\d+)\+(-?\d+)\+(-?\d+)")
    for line in out.splitlines():
        m = pattern.match(line)
        if not m:
            continue
        name, primary, w, h, x, y = m.groups()
        try:
            width, height = int(w), int(h)
            left, top = int(x), int(y)
        except Exception:
            continue
        if width <= 0 or height <= 0:
            continue
        monitors.append({
            "key": (left, top, left + width, top + height),
            "left": left, "top": top,
            "right": left + width, "bottom": top + height,
            "primary": bool(primary),
            "device": name,
        })
    if monitors and not any(m["primary"] for m in monitors):
        monitors[0]["primary"] = True
    return monitors


def _enum_monitors():
    """Zwraca listę WSZYSTKICH aktualnie podłączonych monitorów jako
    słowniki {key, left, top, right, bottom, primary, device}. `device` to
    stabilna nazwa gniazda wyświetlacza z Windows (np. "\\\\.\\DISPLAY1") -
    używamy jej jako trwałej tożsamości monitora, bo w przeciwieństwie do
    `key` (współrzędnych) NIE zmienia się przy samej zmianie rozdzielczości/
    pozycji (np. przy przełączaniu trybu Win+P), tylko przy realnym
    dodaniu/odłączeniu monitora."""
    monitors = []
    if sys.platform != "win32":
        return _enum_monitors_linux()
    try:
        class _RECT(ctypes.Structure):
            _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                        ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

        class _MONITORINFOEXW(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_ulong),
                        ("rcMonitor", _RECT), ("rcWork", _RECT),
                        ("dwFlags", ctypes.c_ulong),
                        ("szDevice", ctypes.c_wchar * 32)]

        MONITORENUMPROC = ctypes.WINFUNCTYPE(
            ctypes.c_int, ctypes.c_ulong, ctypes.c_ulong,
            ctypes.POINTER(_RECT), ctypes.c_double)

        def _cb(hMonitor, hdcMonitor, lprcMonitor, lParam):
            mi = _MONITORINFOEXW()
            mi.cbSize = ctypes.sizeof(_MONITORINFOEXW)
            ctypes.windll.user32.GetMonitorInfoW(hMonitor, ctypes.byref(mi))
            r = lprcMonitor.contents
            monitors.append({
                "key": (r.left, r.top, r.right, r.bottom),
                "left": r.left, "top": r.top,
                "right": r.right, "bottom": r.bottom,
                "primary": bool(mi.dwFlags & 1),  # MONITORINFOF_PRIMARY
                "device": mi.szDevice or None,
            })
            return 1

        ctypes.windll.user32.EnumDisplayMonitors(0, 0, MONITORENUMPROC(_cb), 0)
    except Exception as e:
        print(f"[LockOverlay] Blad enumeracji monitorow: {e}")
    return monitors


def _monitor_id(m):
    """Trwała tożsamość monitora, niezależna od jego bieżącej rozdzielczości
    czy pozycji - jeśli mamy nazwę urządzenia od Windows, używamy jej;
    w przeciwnym razie (np. na środowisku bez tego API) fallback na
    współrzędne, tak jak dotychczas."""
    dev = m.get("device")
    return dev if dev else str(m["key"])


def _crop_monitor(blurred, m, vleft, vtop, monitors):
    """Wycina z jednego zrzutu fragment należący do monitora `m`.

    NAPRAWA (HiDPI): kscreen-doctor podaje pozycje i rozmiary w pikselach
    LOGICZNYCH, a Spectacle/grim zapisują zrzut w pikselach FIZYCZNYCH.
    Przy skalowaniu 125%/150% (typowe na KDE Wayland) stare `crop(box)`
    brało zły fragment - tło blokady było przesunięte/rozciągnięte.
    Skalujemy więc współrzędne proporcjonalnie do faktycznego rozmiaru
    zrzutu.
    """
    virt_w = max(x["right"] for x in monitors) - vleft
    virt_h = max(x["bottom"] for x in monitors) - vtop
    sx = blurred.width / float(max(1, virt_w))
    sy = blurred.height / float(max(1, virt_h))
    left = int(round((m["left"] - vleft) * sx))
    top = int(round((m["top"] - vtop) * sy))
    right = int(round((m["right"] - vleft) * sx))
    bottom = int(round((m["bottom"] - vtop) * sy))
    left = max(0, min(blurred.width - 1, left))
    top = max(0, min(blurred.height - 1, top))
    right = max(left + 1, min(blurred.width, right))
    bottom = max(top + 1, min(blurred.height, bottom))
    return blurred.crop((left, top, right, bottom))


GWLP_WNDPROC = -4
WM_DISPLAYCHANGE = 0x007E


def _hook_display_change(win, on_change):
    """Podpina się pod komunikat Windows WM_DISPLAYCHANGE dla danego okna
    Tk (`win`), żeby wiedzieć NATYCHMIAST (a nie dopiero przy kolejnym
    sprawdzeniu co sekundę), gdy zmieni się konfiguracja monitorów - np.
    dokładnie w momencie, gdy Win+P włącza rozszerzony ekran. `on_change`
    jest wywoływane od razu (na tym samym wątku, co bezpieczne, bo
    _check_monitors samo w sobie jest bezpieczne do wywołania wielokrotnie).

    Jeśli się nie uda (np. nie-Windows / brak uprawnień), zwraca None -
    aplikacja i tak dalej działa w oparciu o zwykłe sprawdzanie co sekundę
    (_check_monitors), to jest tylko przyspieszenie reakcji."""
    try:
        user32 = ctypes.windll.user32
        user32.GetWindowLongPtrW.restype = ctypes.c_void_p
        user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.SetWindowLongPtrW.restype = ctypes.c_void_p
        user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_void_p]
        user32.CallWindowProcW.restype = ctypes.c_long
        user32.CallWindowProcW.argtypes = [ctypes.c_void_p, wintypes.HWND,
                                           wintypes.UINT, wintypes.WPARAM,
                                           wintypes.LPARAM]

        WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_long, wintypes.HWND, wintypes.UINT,
                                     wintypes.WPARAM, wintypes.LPARAM)

        hwnd = win.winfo_id()
        old_proc = user32.GetWindowLongPtrW(hwnd, GWLP_WNDPROC)
        if not old_proc:
            return None

        def _wndproc(hWnd, msg, wParam, lParam):
            # Cała treść w try/except: nieobsłużony wyjątek Pythona w
            # callbacku wywoływanym z kodu C (WndProc) potrafi ubić cały
            # proces, więc musi być tu absolutnie bezpiecznie.
            try:
                if msg == WM_DISPLAYCHANGE:
                    on_change()
            except Exception:
                pass
            return user32.CallWindowProcW(old_proc, hWnd, msg, wParam, lParam)

        new_proc = WNDPROC(_wndproc)
        # WAŻNE: referencja do new_proc musi przeżyć poza tą funkcją,
        # inaczej Python ją posprząta i program wywali się przy pierwszym
        # komunikacie do tego okna. Zwracamy ją, żeby wywołujący trzymał
        # ją na self (np. self._wndproc_ref).
        user32.SetWindowLongPtrW(hwnd, GWLP_WNDPROC, new_proc)
        return new_proc
    except Exception as e:
        print(f"[LockOverlay] Nie udalo sie podpiac WM_DISPLAYCHANGE: {e}")
        return None


def _load_power_icon(size=36):
    """Ikona zasilania w prawym dolnym rogu ekranu blokady. Wczytuje
    assets/power_icon.png jeśli ktoś taki wgrał (patrz
    assets/CZYTAJ_NAZWY_PLIKOW.txt) - jeśli nie, wywołujący sam pokaże
    zapasowy symbol tekstowy "⏻"."""
    if not PIL_OK:
        return None
    path = os.path.join(paths.ASSETS_DIR, "power_icon.png")
    if not os.path.exists(path):
        return None
    try:
        img = Image.open(path).convert("RGBA").resize((size, size), Image.LANCZOS)
        return ImageTk.PhotoImage(img)
    except Exception:
        return None


def _make_power_photo(icon_photo, pressed, size=56):
    """Zaokrąglony, ciemny kafelek z ikoną zasilania (stan normalny/wciśnięty)."""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    inset = 2 if pressed else 0
    box = (inset, inset, size - 1 - inset, size - 1 - inset)
    fill = (8, 13, 26, 245) if pressed else (15, 23, 42, 215)
    try:
        d.rounded_rectangle(box, radius=16, fill=fill,
                            outline=(59, 79, 216, 210), width=1)
    except Exception:
        d.rectangle(box, fill=fill, outline=(59, 79, 216, 210), width=1)
    if icon_photo is not None:
        try:
            base = ImageTk.getimage(icon_photo).convert("RGBA")
            isz = 30 if pressed else 34
            base = base.resize((isz, isz), Image.LANCZOS)
            img.alpha_composite(base, ((size - isz) // 2,
                                       (size - isz) // 2))
        except Exception:
            pass
    return ImageTk.PhotoImage(img)


def _linux_shutdown_command(method, fallback):
    """KDE wykonuje wylogowanie/zamknięcie przez org.kde.Shutdown, dzięki
    czemu nie pojawia się niewidoczne okno autoryzacji polkit na ekranie
    blokady. Gdy usługi KDE nie ma, zostaje standardowy systemctl."""
    qdbus = shutil.which("qdbus6") or shutil.which("qdbus")
    if qdbus:
        return [qdbus, "org.kde.Shutdown", "/Shutdown",
                f"org.kde.Shutdown.{method}"]
    return fallback


def _run_power_action(cmd_args):
    try:
        subprocess.Popen(cmd_args, shell=False)
    except Exception as e:
        print(f"[LockOverlay] Blad akcji zasilania {cmd_args}: {e}")


def _activate_window_via_kwin(caption="Jellyfish Lock"):
    """Na Waylandzie X11-owe SetInputFocus/xdotool nie aktywuje okna
    XWayland. KWin ma skrypt, który ustawia activeWindow po captionie.

    `caption` jest parametrem, bo ten sam mechanizm jest potrzebny także
    ekranowi pauzy ("Jellyfish Pause"). Cała logika D-Bus siedzi w
    `kwin_kiosk` (ładuje skrypt raz, nie zaśmieca KWin)."""
    if sys.platform == "win32":
        return
    try:
        import kwin_kiosk
        kwin_kiosk.activate(caption)
    except Exception:
        pass

class LockOverlay:
    _active = None
    _active_lock = threading.Lock()

    def __init__(self, config, on_unlock_callback=None):
        self.config = config
        self.on_unlock_callback = on_unlock_callback
        self._win = None
        self._unlocked = False
        self._bg_photo = None
        self._done = None
        # --- Obsługa wielu monitorów -------------------------------------
        # Zasada jest teraz CELOWO prosta i "bezpieczna z definicji":
        # self._primary_rect to prostokąt, który FAKTYCZNIE zajmuje w tej
        # chwili okno z PIN-em (sprawdzamy to bezpośrednio, nie po nazwie
        # urządzenia z Windows) - a self._secondary_wins to okna pokrywające
        # (czarno/rozmyciem) KAŻDY pozostały aktualny prostokąt monitora,
        # kluczowane samym prostokątem.
        #
        # Wcześniejsza wersja identyfikowała monitory po nazwie urządzenia
        # Windows (np. "\\.\DISPLAY1"), co miało być "trwałe" niezależnie od
        # zmiany rozdzielczości. Okazało się to fałszywym założeniem:
        # Windows potrafi PRZENUMEROWAĆ te nazwy między monitorami, gdy
        # zmienia się układ (np. Win+P -> Rozszerz włącza wcześniej
        # wyłączony ekran laptopa) - więc "\\.\DISPLAY1" po takiej zmianie
        # mógł zacząć oznaczać zupełnie inny, fizyczny ekran niż przy
        # blokadzie. To prowadziło do poważnych błędów (np. monitor, który
        # miał PIN, zostawał odblokowany, bo kod "myślał", że to już inny
        # monitor).
        #
        # Teraz nazwa urządzenia (self._primary_device / _monitor_crops) są
        # używane WYŁĄCZNIE jako pomocnicza wskazówka (żeby dobrać właściwy
        # zrzut ekranu / uniknąć zbędnego przebudowania okna z PIN-em przy
        # samej zmianie rozdzielczości) - NIGDY do decyzji "czy ten
        # prostokąt ekranu jest pokryty". Ta decyzja zawsze opiera się
        # bezpośrednio na aktualnych prostokątach monitorów zwróconych przez
        # Windows, więc żaden monitor nie może "wypaść" z pokrycia przez
        # pomyłkę w dopasowywaniu tożsamości.
        self._primary_rect = None
        self._primary_device = None
        self._secondary_wins = {}       # rect -> Toplevel
        self._monitor_crops = {}        # nazwa urządzenia (best-effort) -> PIL.Image
        self._bg_canvas = None
        self._virtual_origin = (0, 0)
        # Elementy okna głównego, których pozycja na canvasie zależy od
        # rozmiaru monitora (patrz _move_primary_to) - trzymane na self,
        # żeby dało się je przeliczyć na nowo przy zmianie monitora, a nie
        # tylko przy pierwszym budowaniu okna.
        self._card_item_id = None
        self._power_item_id = None
        self._close_power_menu = None
        self._facts_item_id = None
        self._close_facts_bubble = None
        self._assumed_card_height = 520
        # Windows+P ("Rozszerz"/"Duplikuj"/itd.) na chwilę pokazuje własny,
        # topmost panel wyboru trybu ekranu - _suspend_topmost_until to
        # chwilowe "zawieszenie broni" w wymuszaniu topmost/lift, żeby nasze
        # okno nie tłukło się z nim o pierwszeństwo na wierzchu ekranu.
        self._last_rects = set()
        self._suspend_topmost_until = 0
        self._wndproc_ref = None
        self._kiosk_locked = False
        self._closed = False
        # Tryb okna z `kwin_kiosk.prepare_window` (wayland/kde/managed).
        # Musi mieć wartość domyślną: gdy import lub przygotowanie okna
        # zawiedzie, dalszy kod nie może się wywrócić na `.get` z None.
        self._window_mode = {}

    def show(self):
        with LockOverlay._active_lock:
            existing = LockOverlay._active
            if existing is not None:
                self._done = threading.Event()
                self._done.set()
                try:
                    tk_manager.schedule(existing._bring_to_front)
                except Exception:
                    pass
                return
            LockOverlay._active = self

        if self._closed:
            with LockOverlay._active_lock:
                if LockOverlay._active is self:
                    LockOverlay._active = None
            if self._done:
                self._done.set()
            return

        # Blokujemy Win / Ctrl+Esc / Alt+Tab na poziomie systemu i chowamy
        # pasek zadań, zanim jeszcze zbudujemy okno z PIN-em - inaczej przez
        # ułamek sekundy dałoby się kliknąć w pasek/Start i uciec do
        # przeglądarki (patrz kiosk_block.py po wyjaśnienie dlaczego samo
        # win.bind(...) w Tkinterze na to nie wystarcza).
        try:
            kiosk_block.lock()
            self._kiosk_locked = True
        except Exception as e:
            print(f"[LockOverlay] kiosk_block.lock() error: {e}")

        if self._closed:
            self._close()
            return

        # NAPRAWA (błąd #1 "dodawanie czasu na ekranie blokady"): w momencie
        # gdy ekran blokady faktycznie się pojawia (niezależnie czy z powodu
        # wyczerpania limitu, zdalnej blokady rodzica, czy ręcznej blokady),
        # pozostały czas MUSI być równy 0. Dzięki temu każda ilość minut
        # wpisana później na tym ekranie zawsze buduje się od zera, a nie
        # doklein się do jakiejkolwiek wcześniej zapamiętanej wartości.
        try:
            self.config.zero_remaining()
        except Exception:
            pass

        # NATYCHMIAST pokazujemy okno blokady (ciemne tło), a dopiero
        # POTEM robimy zrzut ekranu i rozmycie w tle.
        self._done = threading.Event()
        # Zrzut startuje RÓWNOLEGLE z budową okna, ale jego wynik jest
        # przyjmowany tylko wtedy, gdy powstał PRZED zmapowaniem okna
        # blokady - zrzut zrobiony później fotografuje już samą blokadę
        # (jednolity ciemny prostokąt), co wyglądało jak „brak zdjęcia
        # w tle”. Gdy zrzut się spóźni, tło bierzemy z tapety pulpitu.
        self._raw = None
        self._raw_at = None
        self._mapped_at = None
        self._raw_ready = threading.Event()
        self._bg_pending = bool(PIL_OK)
        self._revealed = False
        if PIL_OK:
            threading.Thread(target=self._capture_raw, daemon=True,
                             name="LockCapture").start()
        else:
            self._raw_ready.set()
        if self._closed:
            self._close()
            return

        def _build():
            # Siatka bezpieczeństwa: błąd w trakcie budowy okna (np. brak
            # czcionki ikon, wyjątek Tk) nie może zostawić `show()` na
            # zawsze w `self._done.wait()` - dziecko nie mogłoby wtedy
            # odblokować komputera. Zamykamy overlay i kończymy wait.
            # Czekamy na sam SUROWY zrzut pulpitu (bez rozmycia), zanim okno
            # blokady zostanie zmapowane - inaczej zrzut fotografuje juz
            # ciemne okno, przez co zdjecie w tle jest odrzucane i zostaje
            # tapeta/tlo wodne. 2.5 s to bezpiecznik; rozmycie i tak liczy
            # sie rownolegle w _finish_background po pokazaniu okna.
            if PIL_OK:
                try:
                    self._raw_ready.wait(2.5)
                except Exception:
                    pass
            self._mapped_at = time.monotonic()
            try:
                self._create(None)
            except Exception as e:
                print(f"[LockOverlay] Blad budowy okna blokady: {e}")
                try:
                    import debug_log
                    debug_log.log("lock_overlay._create", detail=str(e))
                except Exception:
                    pass
                try:
                    self._close()
                except Exception:
                    pass
                if self._done:
                    self._done.set()

        tk_manager.schedule(_build)
        threading.Thread(target=self._finish_background, daemon=True,
                         name="LockBackground").start()
        self._done.wait()

    def _capture_raw(self):
        """Zrzut pulpitu w tle, z zapisem czasu wykonania (patrz show)."""
        raw = None
        try:
            raw = capture_desktop_image()
        except Exception as e:
            print(f"[LockOverlay] Zrzut pulpitu error: {e}")
        finally:
            self._raw = raw
            self._raw_at = time.monotonic()
            self._raw_ready.set()

    def _finish_background(self):
        """Rozmywa zrzut i nakłada go, gdy zrzut jest wiarygodny."""
        if not PIL_OK:
            return
        try:
            self._raw_ready.wait(9.0)
        except Exception:
            pass
        # `_mapped_at` ustawia wątek budowy okna tuż przed utworzeniem
        # okna; ten wątek może wystartować ułamek sekundy wcześniej
        # i przeczytać jeszcze None. Bez tego oczekiwania poprawny zrzut
        # bywał odrzucany („brak tapety”).
        deadline = time.monotonic() + 5.0
        while self._mapped_at is None and time.monotonic() < deadline:
            time.sleep(0.02)
        if self._closed or self._unlocked:
            return
        raw = self._raw
        at = self._raw_at
        mapped = self._mapped_at
        if raw is None or at is None or mapped is None or at > mapped:
            # Zrzut nieudany albo zrobiony po pokazaniu blokady - lepsza
            # tapeta pulpitu niż jednolity cień.
            try:
                raw = _kde_wallpaper_image()
            except Exception:
                raw = None
            if raw is None:
                _capture_log("brak zrzutu i tapety - nakladam tlo wodne")
                try:
                    tk_manager.schedule(lambda: self._apply_blurred(None))
                except Exception:
                    pass
                return
        try:
            blurred = blur_desktop_image(raw)
        except Exception as e:
            print(f"[LockOverlay] Rozmycie tla error: {e}")
            return
        if self._closed or self._unlocked:
            return
        try:
            tk_manager.schedule(lambda: self._apply_blurred(blurred))
        except Exception:
            pass

    def _apply_blurred(self, blurred):
        if self._unlocked or not self._win:
            return
        try:
            self._set_blurred(blurred)
        except Exception as e:
            print(f"[LockOverlay] Nie udalo sie nalozyc rozmycia: {e}")

    def _set_blurred(self, blurred):
        """Liczy wycinki monitorów i nakłada rozmyte tło (wywoływane
        zarówno synchronicznie, jak i po asynchronicznym zrzucie).

        blurred=None oznacza brak zrzutu (np. zablokowana sesja KDE) -
        wtedy dla każdego monitora powstaje awaryjne tło wodne.
        """
        self._bg_pending = False
        vleft, vtop = self._virtual_origin
        self._monitor_crops = {}
        for m in self._monitors:
            try:
                if blurred is None:
                    crop = make_underwater_background(
                        m["right"] - m["left"], m["bottom"] - m["top"])
                else:
                    crop = _crop_monitor(blurred, m, vleft, vtop, self._monitors)
            except Exception:
                crop = make_underwater_background(
                    m["right"] - m["left"], m["bottom"] - m["top"])
            if crop is not None:
                self._monitor_crops[_monitor_id(m)] = crop
        primary_crop = self._monitor_crops.get(self._primary_device)
        self._primary_crop = primary_crop
        if primary_crop is None or self._bg_canvas is None:
            self._reveal()
            return None
        sw, sh = self._primary_size
        self._bg_photo = ImageTk.PhotoImage(primary_crop.resize((sw, sh)))
        self._bg_canvas.delete("bg")
        self._bg_canvas.create_image(0, 0, image=self._bg_photo,
                                     anchor="nw", tags="bg")
        self._bg_canvas.tag_lower("bg")
        try:
            self._recenter_card()
        except Exception:
            pass
        try:
            self._refresh_card_corners()
        except Exception:
            pass
        self._repaint_secondary_backgrounds()
        self._reveal()
        return primary_crop

    def _reveal(self):
        """Pokazuje okno blokady dopiero, gdy jest w pełni sformatowane
        (tło + karta + rogi), żeby nie było widać przeskakiwania elementów."""
        if getattr(self, "_revealed", True) or self._closed or self._unlocked:
            return
        self._revealed = True
        wins = []
        if self._win:
            wins.append(self._win)
        wins.extend(getattr(self, "_secondary_wins", {}).values())
        for w in wins:
            try:
                w.attributes("-alpha", 1.0)
                w.attributes("-topmost", True)
                w.lift()
            except Exception:
                pass

    def _repaint_secondary_backgrounds(self):
        for rect, w2 in list(getattr(self, "_secondary_wins", {}).items()):
            try:
                if getattr(w2, "_bg_label", None) is not None:
                    continue
                m = next((mm for mm in self._monitors
                          if (mm["left"], mm["top"], mm["right"], mm["bottom"]) == rect),
                         None)
                if m is None:
                    continue
                crop = self._monitor_crops.get(_monitor_id(m))
                if crop is None:
                    continue
                mw = max(1, rect[2] - rect[0])
                mh = max(1, rect[3] - rect[1])
                photo = ImageTk.PhotoImage(crop.resize((mw, mh)))
                lbl = tk.Label(w2, image=photo, bg="#000000", bd=0,
                              highlightthickness=0)
                lbl.image = photo
                lbl.pack(fill="both", expand=True)
                w2._bg_label = lbl
            except Exception:
                pass

    def _bring_to_front(self):
        if self._win:
            try:
                self._win.attributes("-topmost", True)
                self._win.lift()
            except Exception:
                pass
        for w2 in list(self._secondary_wins.values()):
            try:
                w2.attributes("-topmost", True)
                w2.lift()
            except Exception:
                pass

    def _create(self, blurred):
        if self._closed:
            if self._done:
                self._done.set()
            return
        root = tk_manager.get_root()

        monitors = _enum_monitors()
        vleft, vtop = _get_virtual_origin()
        self._virtual_origin = (vleft, vtop)

        if monitors:
            primary = next((m for m in monitors if m["primary"]), monitors[0])
        else:
            # Zapasowo (np. gdyby enumeracja monitorów się nie powiodła):
            # dokładnie dawne zachowanie - jeden ekran wielkości głównego
            # monitora Tk.
            sw0 = root.winfo_screenwidth()
            sh0 = root.winfo_screenheight()
            primary = {"key": (0, 0, sw0, sh0), "left": 0, "top": 0,
                       "right": sw0, "bottom": sh0, "primary": True, "device": None}
            monitors = [primary]

        # Tożsamość monitora "głównego" - nazwa urządzenia jest tu tylko
        # pomocniczą wskazówką (do wyboru zrzutu ekranu / płynnego
        # dopasowania przy zmianie rozdzielczości); prostokąt
        # (self._primary_rect) jest źródłem prawdy o tym, gdzie faktycznie
        # jest okno z PIN-em - patrz komentarz w __init__.
        self._primary_device = _monitor_id(primary)
        self._primary_rect = (primary["left"], primary["top"],
                              primary["right"], primary["bottom"])

        sw = primary["right"] - primary["left"]
        sh = primary["bottom"] - primary["top"]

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
            # Tytuł jest potrzebny, żeby aktywować okno przez KWin
            # (skapion = „Jellyfish Lock”) - patrz kwin_kiosk.
            win.title("Jellyfish Lock")

        # Wspólna konfiguracja „to nie okno, to blokada”: X11 -> bez ramki
        # poza WM; Wayland -> pełny ekran + skrypt KWin (skipTaskbar,
        # skipSwitcher, keepAbove). Szczegóły: kwin_kiosk.prepare_window.
        try:
            import kwin_kiosk
            self._window_mode = kwin_kiosk.prepare_window(
                win, "Jellyfish Lock",
                f"{sw}x{sh}+{primary['left']}+{primary['top']}")
            wayland = bool(self._window_mode.get("wayland"))
        except Exception:
            wayland = sys.platform != "win32" and _is_wayland_session()
            self._window_mode = {"wayland": bool(wayland), "kde": False,
                                 "managed": bool(wayland), "win32": False}
            win.geometry(f"{sw}x{sh}+{primary['left']}+{primary['top']}")
            if sys.platform != "win32" and not wayland:
                win.overrideredirect(True)
            elif sys.platform != "win32":
                win.overrideredirect(False)
                win.attributes("-fullscreen", True)
        if self._window_mode.get("wayland") and not self._window_mode.get("kde"):
            print("[LockOverlay] sesja Wayland bez KWin: czesc skrotow "
                  "kompozytora moze omijac blokade (pelny kiosk = osobna sesja)")
        win.configure(bg="#0f0f1a")
        win.protocol("WM_DELETE_WINDOW", lambda: None)
        # Budujemy okno niewidoczne (alpha 0) i pokazujemy je dopiero, gdy
        # tło, wycentrowanie karty i zaokraglone rogi sa gotowe - wczesniej
        # uzytkownik widzial, jak elementy "formatuja sie" tuz po blokadzie.
        try:
            win.attributes("-alpha", 0.0)
        except Exception:
            self._revealed = True

        # Natychmiastowa reakcja na zmianę monitorów (np. Win+P -> Rozszerz)
        # zamiast czekania do 1 sekundy na kolejne cykliczne sprawdzenie -
        # patrz _hook_display_change.
        def _on_display_change():
            try:
                self._win.after(50, self._check_monitors)
            except Exception:
                pass
        self._wndproc_ref = _hook_display_change(win, _on_display_change)

        bg_canvas = tk.Canvas(win, width=sw, height=sh,
                              highlightthickness=0, bg="#0f0f1a")
        bg_canvas.pack(fill="both", expand=True)
        self._bg_canvas = bg_canvas
        self._monitors = monitors
        self._primary_size = (sw, sh)
        self._monitor_crops = {}
        self._primary_crop = None
        if blurred is not None or (PIL_OK and not getattr(self, "_bg_pending", False)):
            self._set_blurred(blurred)
        primary_crop = self._primary_crop

        # Ciekawostki (Panel Rodzica -> Ciekawostki) - wykrywane TUTAJ,
        # przed przyciskiem zasilania, bo przycisk-meduzka do ciekawostek
        # jest teraz umieszczany OBOK przycisku zasilania (a nie w karcie
        # z PIN-em jak wczesniej) i potrzebuje tej informacji juz na tym
        # etapie budowy okna.
        try:
            import fun_facts
            import accounts_store
            acc = accounts_store.get_account(self.config.sid) if getattr(self.config, "sid", None) else None
            child_id = (acc or {}).get("device_id") or None
            active_facts = fun_facts.get_all_active_facts(child_id)
        except Exception:
            active_facts = []
            child_id = None

        # --- Przycisk zasilania (prawy dolny róg) ---------------------
        # Dostępny bez PIN-u - daje dziecku możliwość wyłączenia/uśpienia/
        # zrestartowania komputera nawet z ekranu blokady, bez potrzeby
        # znajomości kodu rodzica.
        power_icon = _load_power_icon(34)
        if power_icon is None:
            power_icon = icons.photo("power", 34, "#cbd5e1", "bold")

        self._power_normal = None
        self._power_pressed = None
        if PIL_OK and power_icon is not None:
            try:
                self._power_normal = _make_power_photo(power_icon, False)
                self._power_pressed = _make_power_photo(power_icon, True)
            except Exception:
                self._power_normal = None
                self._power_pressed = None

        power_bg = "#0f0f1a"
        if primary_crop is not None:
            try:
                px = primary_crop.getpixel((max(0, sw - 40), max(0, sh - 40)))
                rgb = px[:3] if isinstance(px, tuple) else (px, px, px)
                power_bg = "#%02x%02x%02x" % rgb
            except Exception:
                pass

        power_btn = None
        if self._power_normal is not None:
            # Rysujemy kafelek BEZPOSREDNIO na canvasie (nie w tk.Label):
            # zaokraglone rogi PNG-a maja przezroczystosc, wiec widac przez
            # nie rozmyte tlo. Wczesniej Label z plaskim bg=power_bg dawal
            # widoczna kwadratowa "late" wokol przycisku.
            self._power_item_id = bg_canvas.create_image(
                sw - 24, sh - 24, image=self._power_normal, anchor="se",
                tags=("power_icon",))
        else:
            power_btn = icons.label(win, "power", 36, "#94a3b8", "bold",
                                    bg=power_bg, cursor="hand2")
            self._power_item_id = bg_canvas.create_window(
                sw - 24, sh - 24, window=power_btn, anchor="se")

        def _set_power_photo(photo):
            if photo is None:
                return
            try:
                if power_btn is not None:
                    power_btn.configure(image=photo)
                else:
                    bg_canvas.itemconfig("power_icon", image=photo)
            except Exception:
                pass

        power_menu_ref = {"widget": None}

        def close_power_menu(event=None):
            w = power_menu_ref["widget"]
            if w is not None:
                try:
                    w.destroy()
                except Exception:
                    pass
                power_menu_ref["widget"] = None

        # Zapamiętane na self, żeby _move_primary_to mogło zamknąć menu przy
        # zmianie monitora (patrz tam) - jego pozycja liczona jest tylko przy
        # otwarciu, więc po zmianie ekranu i tak byłaby nieaktualna.
        self._close_power_menu = close_power_menu

        def open_power_menu(event=None):
            if power_menu_ref["widget"] is not None:
                close_power_menu()
                return

            menu = tk.Frame(win, bg="#0f172a", highlightbackground="#3b4fd8",
                            highlightthickness=1)

            def action_row(icon_name, text, color, cmd):
                _ph = icons.photo(icon_name, 18, color, "bold")
                b = tk.Button(menu, text="  " + text if _ph else text, command=cmd,
                         image=_ph, compound="left",
                         bg="#0f172a", fg=color, font=("Segoe UI", 10),
                         relief="flat", cursor="hand2", anchor="w",
                         activebackground="#1e293b", activeforeground=color,
                         bd=0)
                b.image = _ph
                b.pack(fill="x", padx=16, pady=5, ipady=5)

            if sys.platform == "win32":
                shutdown_cmd = ["shutdown", "/s", "/t", "0"]
                sleep_cmd = ["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"]
                restart_cmd = ["shutdown", "/r", "/t", "0"]
            else:
                # Linux/KDE: logind realizuje te akcje dla aktywnej sesji
                # lokalnej. Wcześniej menu miało wyłącznie polecenia Windows
                # i dlatego przycisk był tu całkowicie ukrywany.
                shutdown_cmd = _linux_shutdown_command(
                    "logoutAndShutdown",
                    ["systemctl", "poweroff", "--no-ask-password"])
                sleep_cmd = ["systemctl", "suspend", "--no-ask-password"]
                restart_cmd = _linux_shutdown_command(
                    "logoutAndReboot",
                    ["systemctl", "reboot", "--no-ask-password"])

            action_row("power", lang.t("lock_power_shutdown"), "#ef4444",
                       lambda: _run_power_action(shutdown_cmd))
            action_row("moon", lang.t("lock_power_sleep"), "#e2e8f0",
                       lambda: _run_power_action(sleep_cmd))
            action_row("arrow-counter-clockwise", lang.t("lock_power_restart"), "#e2e8f0",
                       lambda: _run_power_action(restart_cmd))
            action_row("x", lang.t("lock_power_cancel"), "#64748b",
                       close_power_menu)

            # Menu otwiera się "na żądanie" (dopiero po kliknięciu) - więc
            # zamiast sw/sh z chwili budowy okna (mogą już być nieaktualne
            # po zmianie monitora), bierzemy AKTUALNY rozmiar canvasu.
            cur_w = bg_canvas.winfo_width() or sw
            cur_h = bg_canvas.winfo_height() or sh
            bg_canvas.create_window(cur_w - 24, cur_h - 80, window=menu, anchor="se")
            power_menu_ref["widget"] = menu

        def _press_power(event=None):
            _set_power_photo(self._power_pressed)

        def _release_power(event=None):
            _set_power_photo(self._power_normal)
            open_power_menu()

        def _reset_power(event=None):
            _set_power_photo(self._power_normal)

        if power_btn is not None:
            power_btn.bind("<ButtonPress-1>", _press_power)
            power_btn.bind("<ButtonRelease-1>", _release_power)
            power_btn.bind("<Leave>", _reset_power)
        else:
            bg_canvas.tag_bind("power_icon", "<ButtonPress-1>", _press_power)
            bg_canvas.tag_bind("power_icon", "<ButtonRelease-1>", _release_power)
            bg_canvas.tag_bind("power_icon", "<Leave>", _reset_power)
            bg_canvas.tag_bind("power_icon", "<Enter>",
                               lambda e: bg_canvas.config(cursor="hand2"))

        # --- Przycisk ciekawostek (meduzka), LEWY DOLNY RÓG ekranu -----
        # Duża ikonka, bez własnego tła (rysowana wprost na canvasie, więc
        # widać przez nią rozmyty pulpit w tle, tak jak przy przycisku
        # zasilania w przeciwnym rogu) - kliknięcie pokazuje ciekawostkę
        # jako zwykły tekst NAD ikoną (bez dymku/"ogonka" jak w komiksie).
        self._facts_bubble_ref = {"widget": None}
        self._facts_photo = None

        def close_facts_bubble(event=None):
            w = self._facts_bubble_ref["widget"]
            if w is not None:
                try:
                    w.destroy()
                except Exception:
                    pass
                self._facts_bubble_ref["widget"] = None

        self._close_facts_bubble = close_facts_bubble

        FACTS_MARGIN = 24
        FACTS_SIZE = 64

        if active_facts:
            try:
                import branding
                facts_photo = branding.get_logo_photo(FACTS_SIZE, invert=True)  # ekran blokady jest ciemny -> białe logo
            except Exception:
                facts_photo = None

            if facts_photo is not None:
                # Obrazek rysowany BEZPOŚREDNIO na canvasie (a nie jako
                # tk.Label) - dzięki temu przezroczyste tło PNG-a zostaje
                # przezroczyste (widać rozmyty pulpit), zamiast dostawać
                # pełną, kwadratową "łatę" koloru pod spodem.
                self._facts_photo = facts_photo
                self._facts_normal_photo = facts_photo
                self._facts_pressed_photo = None
                if PIL_OK:
                    try:
                        base = ImageTk.getimage(facts_photo).convert("RGBA")
                        small = max(8, int(FACTS_SIZE * 0.92))
                        base = base.resize((small, small), Image.LANCZOS)
                        self._facts_pressed_photo = ImageTk.PhotoImage(base)
                    except Exception:
                        self._facts_pressed_photo = None
                self._facts_item_id = bg_canvas.create_image(
                    FACTS_MARGIN, sh - FACTS_MARGIN, image=facts_photo, anchor="sw",
                    tags=("facts_icon",))
                bg_canvas.tag_bind("facts_icon", "<Enter>",
                                   lambda e: bg_canvas.config(cursor="hand2"))
                bg_canvas.tag_bind("facts_icon", "<Leave>",
                                   lambda e: bg_canvas.config(cursor=""))
                facts_bind_target = ("canvas_tag", "facts_icon")
            else:
                # Brak pliku loga -> awaryjnie emoji w Label (Tk nie potrafi
                # narysować tekstu z przezroczystością wprost na canvasie),
                # więc przynajmniej dopasowujemy jego tło do koloru piksela
                # rozmytego pulpitu w tym miejscu, żeby "łata" była jak
                # najmniej widoczna.
                fallback_bg = "#0f0f1a"
                if primary_crop is not None:
                    try:
                        px = primary_crop.getpixel(
                            (FACTS_MARGIN + 20, sh - FACTS_MARGIN - 20))
                        rgb = px[:3] if isinstance(px, tuple) else (px, px, px)
                        fallback_bg = "#%02x%02x%02x" % rgb
                    except Exception:
                        pass
                facts_btn = icons.label(win, "lightbulb", 44, "#ffffff", "fill",
                                        bg=fallback_bg, cursor="hand2")
                self._facts_item_id = bg_canvas.create_window(
                    FACTS_MARGIN, sh - FACTS_MARGIN, window=facts_btn, anchor="sw")
                facts_bind_target = ("widget", facts_btn)

            facts_icon_cx = FACTS_MARGIN + FACTS_SIZE // 2

            last_fact = {"v": None}
            hide_job = {"id": None}

            def open_facts_bubble(event=None):
                # Każde kliknięcie logo pokazuje NOWĄ ciekawostkę (zastępuje
                # poprzednią). Dymek jest zakotwiczony od dołu, więc dłuższy
                # tekst rośnie w górę zamiast wychodzić poza ekran.
                close_power_menu()

                fact = None
                for _ in range(6):
                    fact = fun_facts.get_random_fact(child_id)
                    if not fact or fact != last_fact["v"]:
                        break
                if not fact:
                    return
                last_fact["v"] = fact
                close_facts_bubble()

                cur_w = bg_canvas.winfo_width() or sw
                cur_h = bg_canvas.winfo_height() or sh

                x_left = FACTS_MARGIN + FACTS_SIZE + 16
                BW = max(160, min(460, cur_w - x_left - FACTS_MARGIN - 8))

                holder = tk.Frame(win, bg="#0f0f1a")
                tk.Label(holder, text=lang.t("fact_label"), bg="#0f0f1a", fg="#ffffff",
                         font=("Segoe UI", 12, "bold"), anchor="w",
                         justify="left").pack(anchor="w")
                tk.Label(holder, text=fact, bg="#0f0f1a", fg="#ffffff",
                         font=("Segoe UI", 11), wraplength=BW,
                         justify="left", anchor="w").pack(anchor="w", pady=(2, 0))
                holder.update_idletasks()

                bg_canvas.create_window(
                    x_left, cur_h - FACTS_MARGIN - FACTS_SIZE // 2,
                    window=holder, anchor="sw")
                self._facts_bubble_ref["widget"] = holder

                # Znika sama po chwili; kolejne kliknięcie odnawia odliczanie.
                if hide_job["id"] is not None:
                    try:
                        win.after_cancel(hide_job["id"])
                    except Exception:
                        pass
                hide_job["id"] = win.after(12000, lambda: (close_facts_bubble()
                                         if self._facts_bubble_ref["widget"] is holder
                                         else None))

            kind, target = facts_bind_target

            def _press_facts(event=None):
                if kind == "canvas_tag":
                    if self._facts_pressed_photo is not None:
                        try:
                            bg_canvas.itemconfig(target,
                                                 image=self._facts_pressed_photo)
                        except Exception:
                            pass
                else:
                    try:
                        target.configure(relief="sunken", bd=1)
                    except Exception:
                        pass

            def _release_facts(event=None):
                if kind == "canvas_tag":
                    if self._facts_normal_photo is not None:
                        try:
                            bg_canvas.itemconfig(target,
                                                 image=self._facts_normal_photo)
                        except Exception:
                            pass
                else:
                    try:
                        target.configure(relief="flat", bd=0)
                    except Exception:
                        pass
                open_facts_bubble()

            def _reset_facts(event=None):
                if kind == "canvas_tag":
                    if self._facts_normal_photo is not None:
                        try:
                            bg_canvas.itemconfig(target,
                                                 image=self._facts_normal_photo)
                        except Exception:
                            pass
                else:
                    try:
                        target.configure(relief="flat", bd=0)
                    except Exception:
                        pass

            if kind == "canvas_tag":
                bg_canvas.tag_bind(target, "<ButtonPress-1>", _press_facts)
                bg_canvas.tag_bind(target, "<ButtonRelease-1>", _release_facts)
                bg_canvas.tag_bind(target, "<Leave>", _reset_facts)
            else:
                target.bind("<ButtonPress-1>", _press_facts)
                target.bind("<ButtonRelease-1>", _release_facts)
                target.bind("<Leave>", _reset_facts)
        else:
            self._facts_item_id = None

        CARD_W = 440
        cx = sw // 2
        cy = sh // 2

        card = tk.Frame(win, bg="#0f172a", bd=0, highlightbackground="#3b4fd8",
                        highlightthickness=2, relief="flat")

        # Trochę więcej miejsca u góry na klikalne logo + ciekawostkę
        # (patrz niżej), żeby karta zmieściła się na ekranie wycentrowana.
        # self._assumed_card_height (a nie lokalna zmienna) - używane też w
        # _move_primary_to, żeby po zmianie monitora karta znów wyszła
        # wycentrowana na NOWYM ekranie.
        top_margin = max(30, (sh - self._assumed_card_height) // 2)
        self._card_item_id = bg_canvas.create_window(
            cx, top_margin, window=card, width=CARD_W, anchor="n")
        self._card_widget = card
        self._card_width = CARD_W
        self._card_corners = []
        self._card_corner_job = None
        self._card_corner_geom = None
        card.bind("<Configure>", self._schedule_card_corners, add="+")
        win.after(150, self._refresh_card_corners)

        def row(text, color="#94a3b8", size=10, bold=False, pady=(4,2)):
            f = ("Segoe UI", size, "bold") if bold else ("Segoe UI", size)
            tk.Label(card, text=text, bg="#0f172a", fg=color,
                     font=f).pack(pady=pady)

        def sep():
            tk.Frame(card, bg="#1e293b", height=1).pack(
                fill="x", padx=20, pady=6)

        row(lang.t("lock_title"), "#f1f5f9", 18, bold=True, pady=(24, 2))
        row(lang.t("lock_subtitle"), "#64748b", 11, pady=(0,12))

        sep()

        row(lang.t("lock_pin_prompt"), "#94a3b8", 10, pady=(8,4))

        def _pin_vcmd(P):
            return P == "" or (P.isdigit() and len(P) <= 4)

        vcmd = (win.register(_pin_vcmd), "%P")

        pin_var = tk.StringVar()
        pin_entry = tk.Entry(card, textvariable=pin_var, show="*",
                             font=("Segoe UI", 22), justify="center",
                             bg="#1e293b", fg="white",
                             insertbackground="white",
                             disabledbackground="#1e293b",
                             disabledforeground="white",
                             relief="flat", bd=0, highlightthickness=0,
                             validate="key", validatecommand=vcmd)
        pin_entry.pack(fill="x", pady=(0, 4), ipady=8, padx=40)
        _round_widget(pin_entry, radius=10, bg="#0f172a")

        status_lbl = tk.Label(card, text="", bg="#0f172a", fg="#ef4444",
                              font=("Segoe UI", 10))
        status_lbl.pack()

        phase_frame = tk.Frame(card, bg="#0f172a")
        phase_frame.pack(pady=(4, 16), padx=40, fill="x")

        phase1 = tk.Frame(phase_frame, bg="#0f172a")
        phase1.pack(fill="x")
        phase2 = tk.Frame(phase_frame, bg="#0f172a")

        def show_phase2():
            phase1.pack_forget()
            phase2.pack(fill="x")
            # Od razu (przed pierwszym przerysowaniem) przelicz wysokosc karty
            # i przesun ja + rogi - wczesniej karta skakala po 80 ms.
            try:
                self._recenter_card()
            except Exception:
                pass
            mins_entry.focus_set()
            mins_entry.select_range(0, "end")

        def show_pin_error(msg):
            status_lbl.config(text=msg)
            pin_var.set("")
            try:
                pin_entry.focus_set()
            except Exception:
                pass

        confirm_btn = tk.Button(phase1, text=lang.t("lock_confirm_pin"),
                                command=lambda: verify_pin(),
                                bg="#2563eb", fg="white",
                                font=("Segoe UI", 11, "bold"),
                                relief="flat", cursor="hand2",
                                activebackground="#1d4ed8",
                                activeforeground="white",
                                bd=0, highlightthickness=0)
        confirm_btn.pack(fill="x", ipady=8)

        lockout_until = [0.0]

        def _lockout_tick():
            if not self._win or not win.winfo_exists():
                return
            left = max(0, int(lockout_until[0] - time.time() + 0.999))
            if left <= 0:
                try:
                    pin_entry.config(state="normal")
                    confirm_btn.config(state="normal")
                except Exception:
                    pass
                status_lbl.config(text="")
                try:
                    pin_entry.focus_set()
                except Exception:
                    pass
                return
            status_lbl.config(text=lang.t("lock_pin_locked", s=left))
            try:
                win.after(1000, _lockout_tick)
            except Exception:
                pass

        def start_lockout(seconds):
            lockout_until[0] = time.time() + max(1, int(seconds))
            try:
                pin_var.set("")
                pin_entry.config(state="disabled")
                confirm_btn.config(state="disabled")
            except Exception:
                pass
            _lockout_tick()

        def verify_pin(event=None):
            pin = pin_var.get().strip()
            if not pin:
                show_pin_error(lang.t("lock_wrong_pin"))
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
                status_lbl.config(text="")
                pin_entry.config(state="disabled")
                confirm_btn.config(state="disabled")
                show_phase2()
            elif locked and int(locked) > 0:
                start_lockout(int(locked))
            elif not self.config.has_pin():
                show_pin_error(lang.t("lock_no_pin"))
            else:
                show_pin_error(lang.t("lock_wrong_pin"))

        pin_entry.bind("<Return>", verify_pin)

        tk.Label(phase2, text=lang.t("lock_how_many"),
                 bg="#0f172a", fg="#94a3b8",
                 font=("Segoe UI", 10)).pack(pady=(0, 4))

        mins_var = tk.StringVar(value="30")
        mins_entry = tk.Entry(phase2, textvariable=mins_var,
                              font=("Segoe UI", 22), justify="center",
                              bg="#1e293b", fg="white",
                              insertbackground="white",
                              relief="flat", bd=0, highlightthickness=0)
        mins_entry.pack(fill="x", pady=(0, 8), ipady=6)
        _round_widget(mins_entry, radius=10, bg="#0f172a")

        mins_status = tk.Label(phase2, text="", bg="#0f172a", fg="#ef4444",
                               font=("Segoe UI", 10))
        mins_status.pack()

        def confirm_unlock(event=None):
            try:
                mins = int(mins_var.get())
                if mins <= 0:
                    raise ValueError()
            except Exception:
                mins_status.config(text=lang.t("lock_enter_pos"))
                return
            self.config.add_extra_minutes(mins)
            self._unlocked = True

            # NAPRAWA (pasek zadań długo się "wczytywał" po odblokowaniu):
            # appwrite_client.push_state() to zapytanie sieciowe (do 8s
            # timeoutu) - wcześniej wołane TU, na wątku UI, PRZED
            # self._close(). Skoro to właśnie _close() przywraca pasek
            # zadań (kiosk_block.unlock()), cały ekran czekał na sieć,
            # zanim pasek w ogóle wrócił. Teraz wysyłamy stan do Appwrite w
            # tle, a okno zamykamy (i pasek przywracamy) natychmiast.
            try:
                import appwrite_client
                appwrite_client.push_state_now(self.config)
            except Exception:
                pass

            if self.on_unlock_callback:
                threading.Thread(target=self.on_unlock_callback,
                                 daemon=True).start()
            self._close()

        mins_entry.bind("<Return>", confirm_unlock)

        tk.Button(phase2, text=lang.t("lock_unlock"),
                  command=confirm_unlock,
                  bg="#16a34a", fg="white",
                  font=("Segoe UI", 11, "bold"),
                  relief="flat", cursor="hand2",
                  activebackground="#15803d",
                  activeforeground="white",
                  bd=0, highlightthickness=0).pack(fill="x", ipady=8)

        sep()

        tk.Button(card,
                  text=lang.t("lock_winl"),
                  command=lock_workstation,
                  bg="#0f172a", fg="#64748b",
                  font=("Segoe UI", 10),
                  relief="flat", cursor="hand2",
                  activebackground="#1e293b",
                  activeforeground="#94a3b8",
                  bd=0, highlightthickness=0).pack(pady=(0, 16), padx=40, fill="x", ipady=6)

        tk.Label(card, text=lang.t("lock_footer"),
                 bg="#0f172a", fg="#1e293b",
                 font=("Segoe UI", 9)).pack(pady=(0, 14))

        # Rzeczywista wysokosc karty bywa inna niz _assumed_card_height
        # (np. 404 zamiast 520) - po zbudowaniu zawartosci przesuwamy karte
        # tak, zeby byla wycentrowana pionowo (wczesniej byla widocznie
        # przesunieta w gore).
        try:
            card.update_idletasks()
            real_h = card.winfo_reqheight()
            if real_h > 10:
                self._assumed_card_height = real_h
                bg_canvas.coords(self._card_item_id, cx,
                                 max(30, (sh - real_h) // 2))
                self._card_corner_geom = None
        except Exception:
            pass

        for key in ["<Escape>", "<Alt-Tab>", "<Alt-F4>",
                    "<Control-Escape>", "<Super_L>", "<Super_R>",
                    "<Control-w>", "<Control-W>"]:
            win.bind(key, lambda e: "break")

        def _reclaim_focus_and_grab(force=False):
            """Wymusza fokus i globalny grab klawiatury.

            NAPRAWA (Arch): `win.grab_set_global()` wywołane tuż po
            pokazaniu okna potrafi się nie udać („grab failed”) - KWin
            trzyma wtedy własny grab w trakcie animacji pełnoekranowej
            albo okno nie jest jeszcze widoczne. Wcześniej nie było
            ponowienia, więc ekran blokady był widoczny, ale Alt+Tab i
            Super dalej działały. Teraz próbujemy kilka razy, a potem
            pilnujemy tego w keep_on_top.

            `force=True` (siatka startowa) pomija dławienie; z
            keep_on_top wołamy co 400 ms, więc faktyczną aktywację
            ograniczamy do raz na 1,5 s - częstsze `focus_force`/grab
            mogą wywołać animację fokusu KWin, czyli dokładnie to
            „skakanie” pulpitu, na które było zgłoszenie.
            """
            if not self._win or self._unlocked:
                return
            now = time.time()
            if not force and now - getattr(self, "_last_reclaim", 0.0) < 1.5:
                return
            self._last_reclaim = now

            try:
                focused = self._win.focus_displayof() is not None
            except Exception:
                focused = True
            if focused:
                # Fokus wrócił - budżet na ponowne aktywacje przez KWin
                # odnawia się, więc kolejna utrata fokusu też zostanie
                # naprawiona.
                self._kwin_budget = 15
            if not focused:
                try:
                    self._win.lift()
                    self._win.attributes("-topmost", True)
                    self._win.focus_force()
                except Exception:
                    pass
                if sys.platform != "win32" and _is_wayland_session():
                    # Na Waylandzie XSetInputFocus bywa ignorowany -
                    # prosimy KWin o aktywację. Każde wywołanie to dwa
                    # procesy gdbus, więc mamy ograniczony budżet prób:
                    # gdy KWin raz aktywował okno, dalsze wołanie tylko
                    # mruga ekranem.
                    budget = getattr(self, "_kwin_budget", 15)
                    if budget > 0:
                        self._kwin_budget = budget - 1
                        _activate_window_via_kwin()
            try:
                if sys.platform == "win32":
                    self._win.grab_set()
                elif self._win.grab_current() is None:
                    self._win.grab_set_global()
            except Exception as e:
                if not getattr(self, "_grab_fail_reported", False):
                    self._grab_fail_reported = True
                    print("[LockOverlay] grab_set_global nieudany "
                          f"(ponawiam w tle): {e}")

        def _install_grab(attempt=0):
            _reclaim_focus_and_grab(force=True)
            try:
                missing = (self._win is not None and
                           not self._unlocked and
                           self._win.grab_current() is None)
            except Exception:
                missing = False
            if missing and attempt < 12 and self._win:
                try:
                    self._win.after(300, lambda: _install_grab(attempt + 1))
                except Exception:
                    pass

        def keep_on_top():
            if self._win and not self._unlocked:
                try:
                    # Podczas chwilowego "zawieszenia broni" (tuż po
                    # wykryciu zmiany monitorów, np. przez Win+P) nie
                    # wymuszamy topmost/lift - inaczej nasze okno miga,
                    # bijąc się o pierwszeństwo z systemowym panelem
                    # przełączania ekranu, i nic nie da się kliknąć.
                    if time.time() >= self._suspend_topmost_until:
                        need = True
                        if sys.platform != "win32":
                            # Linux/Wayland: okno jest zarządzane przez KWin.
                            # Bezwarunkowy `lift()` co 400 ms kazał
                            # kompozytorowi podnosić okno w kółko, co widać
                            # jako mruganie/animację całego ekranu. Podnosimy
                            # tylko wtedy, gdy fokus naprawdę uciekł.
                            try:
                                need = self._win.focus_displayof() is None
                            except Exception:
                                need = True
                        if need:
                            self._win.attributes("-topmost", True)
                            self._win.lift()
                            for w2 in list(self._secondary_wins.values()):
                                try:
                                    w2.attributes("-topmost", True)
                                    w2.lift()
                                except Exception:
                                    pass
                            # Fokus/grab mógł przejąć KWin albo inna
                            # aplikacja (np. po Alt+Tab) - wracamy na wierzch.
                            _reclaim_focus_and_grab()

                    self._win.after(400, keep_on_top)
                except Exception:
                    pass
        win.after(400, keep_on_top)

        try:
            win.wait_visibility()
            win.update_idletasks()
            win.lift()
            win.focus_force()
            pin_entry.focus_set()
            _install_grab()
            # KWin: zdejmij ramkę/wpis w pasku zadań i aktywuj okno. Bez
            # tego blokada zachowywała się jak zwykłe okno (Alt+Tab, pasek).
            try:
                import kwin_kiosk
                kwin_kiosk.enforce_async(win, "Jellyfish Lock")
            except Exception:
                pass
            if sys.platform != "win32" and shutil.which("xdotool"):
                # Dodatkowa siatka dla sesji X11 pod KDE: standardowe
                # windowactivate X11. Na Waylandzie KWin to zwykle
                # ignoruje, ale nie zaszkodzi (jeden proces na start).
                try:
                    subprocess.Popen(
                        ["xdotool", "search", "--name", "Jellyfish Lock",
                         "windowactivate"],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    )
                except Exception:
                    pass
        except Exception:
            try:
                pin_entry.focus_set()
            except Exception:
                pass

        def _keep_pin_focus():
            try:
                # Fokus pola PIN przywracamy TYLKO wtedy, gdy okno blokady
                # naprawdę ma fokus klawiatury. Wcześniej wołaliśmy
                # `focus_force()` co 300 ms także wtedy, gdy okna w ogóle
                # nie było na wierzchu - na Waylandzie każda taka próba
                # aktywacji wywołuje animację fokusu KWin (mruganie
                # całego ekranu). Samo odzyskiwanie fokusu okna robi
                # _reclaim_focus_and_grab (z dławieniem).
                if (self._win and not self._unlocked and
                        phase1.winfo_ismapped() and
                        pin_entry.winfo_exists() and
                        self._win.focus_displayof() is not None and
                        pin_entry.focus_displayof() is not pin_entry):
                    pin_entry.focus_force()
                if self._win and not self._unlocked:
                    win.after(300, _keep_pin_focus)
            except Exception:
                pass
        win.after(300, _keep_pin_focus)

        # --- Pozostałe monitory (jeśli jest ich więcej niż jeden) --------
        # Na monitorze głównym mamy już pełny ekran blokady (PIN, itd.);
        # każdy inny monitor musi też zostać w całości zasłonięty (rozmyty
        # zrzut ekranu), żeby nie zostawał kawałek odsłoniętego, klikalnego
        # pulpitu. Dodatkowo pilnujemy, czy w trakcie blokady ktoś nie
        # zmieni układu monitorów (dołączy nowy, zmieni kolejność, itd.).
        self._secondary_wins = {}
        self._last_rects = {(m["left"], m["top"], m["right"], m["bottom"]) for m in monitors}
        self._reconcile_monitors(monitors)
        win.after(1000, self._check_monitors)

        if not getattr(self, "_bg_pending", False):
            # Brak tła liczonego w tle - wszystko jest już gotowe.
            try:
                self._refresh_card_corners()
            except Exception:
                pass
            self._reveal()
        else:
            # Bezpiecznik: gdyby tło z jakiegoś powodu nie przyszło, okno
            # musi się pokazać mimo wszystko.
            try:
                win.after(2500, self._reveal)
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
        """Zaokrągla rogi karty z PIN-em, zachowując rozmyte tło pod nimi.

        Karta jest okienkiem Tk (nie da się jej ustawić przezroczystych
        rogów), więc w każdym rogu kładziemy mały obrazek wycięty z tego
        samego rozmytego zrzutu ekranu, z domalowanym łukiem obramowania.
        Dzięki temu zaokrąglenie wygląda jak prawdziwe, a nie jak łata.
        """
        self._card_corner_job = None
        card = getattr(self, "_card_widget", None)
        crop = getattr(self, "_primary_crop", None)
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
        # Ramkę karty rysujemy sami (2 px), żeby nie została kwadratowa
        # pod zaokrąglonymi nakładkami.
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
                edge = tk.Frame(card, bg="#3b4fd8", bd=0,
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
                # Poza zaokrągleniem (róg kwadratu) ma zostać tło ekranu;
                # resztę nakładki wypełniamy kolorem karty.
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
                # Wnętrze koła w rogu to karta, reszta kwadratu to tło.
                md.ellipse(bbox, fill=0)
                img = Image.composite(bg_part, card_part, mask)
                d = ImageDraw.Draw(img)
                border_rgba = (59, 79, 216, 255)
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

    def _recenter_card(self):
        """Centruje karte z PIN-em w pionie wedlug jej AKTUALNEJ wysokosci
        (po dodaniu pola „Ile minut” karta rosnie)."""
        card = getattr(self, "_card_widget", None)
        canvas = getattr(self, "_bg_canvas", None)
        if card is None or canvas is None or self._card_item_id is None:
            return
        try:
            if not card.winfo_exists() or not canvas.winfo_exists():
                return
            card.update_idletasks()
            ch = card.winfo_reqheight()
            if ch <= 2:
                ch = card.winfo_height()
            if ch <= 2:
                return
            self._assumed_card_height = ch
            mh = canvas.winfo_height()
            if mh <= 1 and self._primary_rect:
                mh = self._primary_rect[3] - self._primary_rect[1]
            if mh <= 1:
                return
            coords = canvas.coords(self._card_item_id)
            cx = coords[0] if len(coords) >= 2 else (canvas.winfo_width() // 2)
            canvas.coords(self._card_item_id, cx, max(30, (mh - ch) // 2))
            self._card_corner_geom = None
            # Od razu przerysuj rogi (a nie po 40 ms), zeby przy zmianie
            # wysokosci karty (faza 2) nie bylo widac starych rogow w zlym
            # miejscu ani skoku karty.
            self._refresh_card_corners()
        except Exception:
            pass

    def _move_primary_to(self, m):
        """Przenosi okno GŁÓWNE (z PIN-em) na monitor opisany przez `m`
        (słownik z _enum_monitors) - obsługuje zarówno zwykłą zmianę
        rozdzielczości/pozycji TEGO SAMEGO fizycznego monitora, jak i
        sytuację, gdy trzeba wybrać zupełnie inny monitor jako główny
        (bo poprzedni zniknął z układu)."""
        rect = (m["left"], m["top"], m["right"], m["bottom"])
        mw, mh = rect[2] - rect[0], rect[3] - rect[1]
        if mw <= 0 or mh <= 0:
            return

        self._primary_rect = rect
        self._primary_device = _monitor_id(m)

        # Jeśli ten monitor miał dotąd swoje "drugorzędne" (czarne/rozmyte)
        # okno, zamykamy je - zaraz stanie się na nim głównym oknem z PIN-em.
        old_secondary = self._secondary_wins.pop(rect, None)
        if old_secondary is not None:
            try:
                old_secondary.destroy()
            except Exception:
                pass

        if not self._win:
            return
        try:
            self._win.geometry(f"{mw}x{mh}+{rect[0]}+{rect[1]}")
            if self._bg_canvas is not None:
                # Rozmiar canvasu dopasowujemy zawsze (żeby tło wypełniało
                # całe okno niezależnie od tego, czy mamy dla niego zrzut
                # ekranu) - a sam obrazek podmieniamy tylko, gdy go mamy;
                # w przeciwnym razie zostaje zwykłe ciemne tło, zamiast
                # rozciągniętego/za małego starego zrzutu z innego monitora.
                self._bg_canvas.configure(width=mw, height=mh)
                self._bg_canvas.delete("bg")
                crop = self._get_or_capture_crop(m)
                self._primary_crop = crop
                if crop is not None:
                    self._bg_photo = ImageTk.PhotoImage(crop.resize((mw, mh)))
                    self._bg_canvas.create_image(0, 0, image=self._bg_photo,
                                                 anchor="nw", tags="bg")
                    self._bg_canvas.tag_lower("bg")

                # NAPRAWA (błąd "UI nie dostosowuje się po zmianie
                # monitora"): karta z PIN-em i przycisk zasilania zostały
                # umieszczone na canvasie współrzędnymi (cx, top_margin),
                # (sw-24, sh-24) wyliczonymi RAZ, przy budowie okna dla
                # PIERWSZEGO monitora. Samo powiększenie/zmniejszenie
                # canvasu (wyżej) NIE przesuwa już istniejących na nim
                # elementów - więc np. po przełączeniu z zewnętrznego
                # monitora na (węższy) ekran laptopa cała karta zostawała
                # wyśrodkowana tak, jakby ekran wciąż miał starą, większą
                # szerokość/wysokość. Dlatego przy KAŻDEJ zmianie monitora
                # głównego przeliczamy ich pozycję na nowo, względem
                # aktualnych wymiarów (mw, mh).
                new_cx = mw // 2
                new_top_margin = max(30, (mh - self._assumed_card_height) // 2)
                if self._card_item_id is not None:
                    self._bg_canvas.coords(self._card_item_id, new_cx, new_top_margin)
                    self._card_corner_geom = None
                    try:
                        self._refresh_card_corners()
                    except Exception:
                        pass
                if self._power_item_id is not None:
                    self._bg_canvas.coords(self._power_item_id, mw - 24, mh - 24)
                if self._facts_item_id is not None:
                    self._bg_canvas.coords(self._facts_item_id, 24, mh - 24)
                # Ewentualne otwarte menu zasilania/dymek z ciekawostką miałyby
                # teraz nieaktualną pozycję (liczoną względem starego rozmiaru
                # ekranu) - prościej i bezpieczniej po prostu je zamknąć.
                if self._close_power_menu is not None:
                    try:
                        self._close_power_menu()
                    except Exception:
                        pass
                if self._close_facts_bubble is not None:
                    try:
                        self._close_facts_bubble()
                    except Exception:
                        pass
        except Exception:
            pass

    def _get_or_capture_crop(self, m):
        """Zwraca rozmyty zrzut ekranu dla monitora `m` - z pamięci
        podręcznej (self._monitor_crops), jeśli już go mamy (bo monitor był
        podłączony w chwili pojawienia się ekranu blokady). Jeśli nie -
        czyli monitor podłączono DOPIERO PO tym, jak ekran blokady już się
        pokazał (np. podłączenie zewnętrznego ekranu do laptopa w trakcie
        blokady) - robimy świeży zrzut na poczekaniu i zapamiętujemy go, tak
        żeby taki monitor też dostał rozmyte tło zamiast czerni.

        Wynik cache'owany w self._monitor_crops, więc realny zrzut/blur
        (kosztowna operacja) wykonuje się co najwyżej raz na monitor, nie
        przy każdym sprawdzeniu (_check_monitors woła to co sekundę)."""
        mid = _monitor_id(m)
        crop = self._monitor_crops.get(mid)
        if crop is not None or not PIL_OK:
            return crop
        if getattr(self, "_bg_pending", False):
            # Tło startowe jeszcze się liczy w tle - nie blokujemy wątku Tk
            # synchronicznym zrzutem; _repaint_secondary_backgrounds doda
            # obrazek, gdy tło będzie gotowe.
            return None
        try:
            blurred = take_blurred_screenshot()
            if blurred is None:
                crop = make_underwater_background(
                    m["right"] - m["left"], m["bottom"] - m["top"])
                if crop is not None:
                    self._monitor_crops[mid] = crop
                return crop
            # Wirtualny pulpit mógł się poszerzyć wraz z nowym monitorem -
            # liczymy origin na nowo zamiast polegać na tym sprzed blokady.
            vleft, vtop = _get_virtual_origin()
            current = _enum_monitors() or self._monitors
            crop = _crop_monitor(blurred, m, vleft, vtop, current)
            self._monitor_crops[mid] = crop
            return crop
        except Exception as e:
            print(f"[LockOverlay] Nie udalo sie zrobic zrzutu dla nowego monitora: {e}")
            return make_underwater_background(
                m["right"] - m["left"], m["bottom"] - m["top"])

    def _create_secondary_window(self, rect, m):
        """Tworzy okno przykrywające DOKŁADNIE ten jeden prostokąt ekranu
        (rozmyty zrzut, jeśli go mamy albo dopiero co zrobimy dla tego
        monitora - patrz _get_or_capture_crop - w przeciwnym razie czerń).
        Odizolowane w try/except - błąd przy jednym monitorze nie może
        przerwać przebudowy pozostałych ani ubić pętli sprawdzającej."""
        root = tk_manager.get_root()
        mw, mh = rect[2] - rect[0], rect[3] - rect[1]
        if mw <= 0 or mh <= 0:
            return
        try:
            w2 = tk_manager.create_toplevel(root)
            w2.geometry(f"{mw}x{mh}+{rect[0]}+{rect[1]}")
            w2.overrideredirect(True)
            w2.attributes("-topmost", True)
            w2.configure(bg="#000000")
            w2.protocol("WM_DELETE_WINDOW", lambda: None)
            if not getattr(self, "_revealed", True):
                # Okno główne jeszcze się buduje - nie pokazuj czarnego tła
                # na pozostałych monitorach przed czasem.
                try:
                    w2.attributes("-alpha", 0.0)
                except Exception:
                    pass

            crop = self._get_or_capture_crop(m)
            if crop is not None:
                try:
                    photo = ImageTk.PhotoImage(crop.resize((mw, mh)))
                    lbl = tk.Label(w2, image=photo, bg="#000000", bd=0,
                                  highlightthickness=0)
                    lbl.image = photo
                    lbl.pack(fill="both", expand=True)
                    w2._bg_label = lbl
                except Exception:
                    pass
            # brak crop (np. PIL niedostępny albo błąd zrzutu) -> zostaje
            # czarne tło ustawione wyżej na oknie

            for key in ["<Escape>", "<Alt-Tab>", "<Alt-F4>",
                        "<Control-Escape>", "<Super_L>", "<Super_R>",
                        "<Control-w>", "<Control-W>"]:
                w2.bind(key, lambda e: "break")

            self._secondary_wins[rect] = w2
        except Exception as e:
            print(f"[LockOverlay] Nie udalo sie zbudowac okna dla monitora {rect}: {e}")

    def _reconcile_monitors(self, current_monitors):
        """Sedno całej obsługi wielu monitorów, wywoływane przy KAŻDYM
        sprawdzeniu (co sekundę i natychmiast przy WM_DISPLAYCHANGE).
        Gwarantuje prosty, twardy niezmiennik: KAŻDY aktualny prostokąt
        monitora zwrócony przez Windows jest pokryty - albo przez główne
        okno z PIN-em (self._primary_rect), albo przez okno drugorzędne
        (self._secondary_wins, kluczowane samym prostokątem).

        Celowo NIE polega na "trwałej tożsamości" monitora (nazwie
        urządzenia Windows) do podjęcia tej decyzji - tylko do (opcjonalnego,
        niekrytycznego dla bezpieczeństwa) wyboru zrzutu ekranu. Nazwa
        urządzenia bywa przez Windows PRZENUMEROWANA, gdy zmienia się układ
        (np. Win+P -> Rozszerz włącza wcześniej wyłączony ekran laptopa) -
        oparcie na niej wyłącznie doprowadziło wcześniej do poważnego błędu
        (monitor z PIN-em zostawał odblokowany, bo kod błędnie "myślał", że
        to inny monitor). Prostokąty nie kłamią: obojętnie jak Windows
        nazwie/przenumeruje monitory, ich aktualne położenie/rozmiar zawsze
        jest znane wprost z _enum_monitors, więc pokrycie nigdy nie może
        "wypaść" przez pomyłkę w dopasowywaniu nazw."""
        if not current_monitors:
            return

        current_rects = {(m["left"], m["top"], m["right"], m["bottom"])
                         for m in current_monitors}
        by_rect = {(m["left"], m["top"], m["right"], m["bottom"]): m
                  for m in current_monitors}

        # 1) Czy monitor główny (z PIN-em) nadal istnieje w tym samym
        #    miejscu? Jeśli nie - albo zmienił rozdzielczość/pozycję (ta
        #    sama fizyczna maszyna, dopasowujemy po nazwie urządzenia),
        #    albo zniknął całkiem (wybieramy nowy monitor główny).
        if self._primary_rect not in current_rects:
            candidate = next((m for m in current_monitors
                              if _monitor_id(m) == self._primary_device), None)
            if candidate is None:
                candidate = next((m for m in current_monitors if m["primary"]),
                                 current_monitors[0])
                print("[LockOverlay] Monitor glowny (z PIN-em) zniknal albo "
                      f"zmienil sie nie do poznania - przenosze na {_monitor_id(candidate)}")
            self._move_primary_to(candidate)

        # 2) Każdy INNY aktualny prostokąt musi mieć okno drugorzędne -
        #    dokładnie na nim, bez zbędnego niszczenia/tworzenia tych, co
        #    już są (żeby nie migać).
        wanted_rects = current_rects - {self._primary_rect}

        for rect in list(self._secondary_wins.keys()):
            if rect not in wanted_rects:
                try:
                    self._secondary_wins[rect].destroy()
                except Exception:
                    pass
                del self._secondary_wins[rect]

        for rect in wanted_rects:
            if rect in self._secondary_wins:
                continue  # już pokryte - nic nie rób
            self._create_secondary_window(rect, by_rect[rect])

    def _check_monitors(self):
        """Wywoływane co sekundę (i dodatkowo natychmiast przy
        WM_DISPLAYCHANGE - patrz _hook_display_change), dopóki ekran
        blokady jest aktywny. Woła _reconcile_monitors, która pilnuje, żeby
        KAŻDY aktualny monitor był pokryty.

        Całość jest zawinięta w try/except: błąd w trakcie przebudowy nie
        może ubić tej pętli na stałe (bo self._win.after nie zostałoby
        ponownie zaplanowane), co skutkowałoby tym, że KAŻDA kolejna
        zmiana monitorów przestałaby być w ogóle wykrywana do końca
        blokady ekranu."""
        if self._unlocked or not self._win:
            return
        try:
            current = _enum_monitors()
            if current:
                current_rects = {(m["left"], m["top"], m["right"], m["bottom"])
                                 for m in current}
                if current_rects != self._last_rects:
                    # Zawieszamy na chwilę wymuszanie topmost/lift, żeby
                    # nasze okna nie migotały, walcząc o pierwszeństwo z
                    # systemowym panelem Win+P / trwającą zmianą trybu
                    # ekranu.
                    self._suspend_topmost_until = time.time() + 2.5
                    self._last_rects = current_rects
                self._reconcile_monitors(current)
        except Exception as e:
            print(f"[LockOverlay] Blad w _check_monitors: {e}")
        try:
            self._win.after(1000, self._check_monitors)
        except Exception:
            pass

    def _close(self):
        self._closed = True
        if self._kiosk_locked:
            self._kiosk_locked = False
            try:
                kiosk_block.unlock()
            except Exception as e:
                print(f"[LockOverlay] kiosk_block.unlock() error: {e}")
        for w2 in list(self._secondary_wins.values()):
            try:
                w2.destroy()
            except Exception:
                pass
        self._secondary_wins = {}
        if self._win:
            try:
                self._win.grab_release()
                self._win.destroy()
            except Exception:
                pass
            self._win = None
        with LockOverlay._active_lock:
            if LockOverlay._active is self:
                LockOverlay._active = None
        if self._done:
            self._done.set()

def show_lock_overlay(config, on_unlock_callback=None):
    def _run():
        overlay = LockOverlay(config, on_unlock_callback)
        overlay.show()
    t = threading.Thread(target=_run, daemon=True)
    t.start()
    return t
