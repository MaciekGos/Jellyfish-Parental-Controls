"""Generuje assets/setup_splash.png - okno startowe instalatora.

Obraz jest w pelni statyczny (tlo, logo, napisy w jezyku angielskim oraz
pusty tor paska postepu). Animowany pasek rysuje nakladka Tcl z
JellyfishSetup.spec, korzystajac z ponizszych stalych geometrii.
"""
import os
import sys

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageOps

W, H = 620, 360
SS = 2

# Geometria paska postepu (1x) - MUSI byc zgodna z JellyfishSetup.spec.
BAR_X0 = 218
BAR_X1 = 572
BAR_Y = 250
BAR_H = 12

# Kolor chroma-key okna splash (zgodny z JellyfishSetup.spec). Musi byc ciemny
# i nie moze wystepowac w obrazie, inaczej powstaną dziury w tle.
CHROMA_HEX = "#0b1020"

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _hex(c):
    c = c.lstrip("#")
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))


def _lerp_hex(a, b, t):
    ra, rb = _hex(a), _hex(b)
    return tuple(int(round(x + (y - x) * t)) for x, y in zip(ra, rb))


def _font(names, size):
    for name in names:
        for base in (os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"), ""):
            path = os.path.join(base, name) if base else name
            try:
                if os.path.isfile(path):
                    return ImageFont.truetype(path, size)
            except Exception:
                pass
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _vertical_gradient(w, h, top, bottom):
    img = Image.new("RGB", (w, h))
    d = ImageDraw.Draw(img)
    a, b = _hex(top), _hex(bottom)
    for y in range(h):
        t = y / max(1, h - 1)
        d.line([(0, y), (w, y)], fill=tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3)))
    return img.convert("RGBA")


def _glow(w, h, box, color, blur):
    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(layer).ellipse(box, fill=color)
    return layer.filter(ImageFilter.GaussianBlur(blur))


def build_splash(logo_path):
    w, h = W * SS, H * SS

    base = _vertical_gradient(w, h, "#10152f", "#070b16")

    # Miekkie poswiaty: fioletowa po lewej (za logo), blykitna po prawej.
    base = Image.alpha_composite(
        base, _glow(w, h, [-w * 0.28, -h * 0.42, w * 0.48, h * 0.72],
                    (109, 74, 255, 135), 70 * SS))
    base = Image.alpha_composite(
        base, _glow(w, h, [w * 0.55, h * 0.45, w * 1.25, h * 1.35],
                    (56, 189, 248, 58), 85 * SS))
    base = Image.alpha_composite(
        base, _glow(w, h, [w * 0.35, -h * 0.35, w * 1.10, h * 0.35],
                    (99, 102, 241, 42), 80 * SS))

    # Logo (czarna sylwetka z kanalem alfa) - kolorujemy na bialo-lawendowy gradient.
    logo = None
    if logo_path and os.path.isfile(logo_path):
        src = Image.open(logo_path).convert("RGBA")
        # Logo ma czarna sylwetke na nieprzezroczystym bialym tle w obrebie
        # obrysu - ksztalt wyznacza ciemnosc piksela, a nie sam kanal alfa.
        shape = ImageChops.multiply(ImageOps.invert(ImageOps.grayscale(src)),
                                    src.getchannel("A"))
        bbox = shape.getbbox()
        if bbox:
            shape = shape.crop(bbox)
        target = 164 * SS
        scale = min(target / shape.width, target / shape.height)
        lw, lh = max(1, int(shape.width * scale)), max(1, int(shape.height * scale))
        alpha = shape.resize((lw, lh), Image.LANCZOS)
        grad = Image.new("RGBA", (lw, lh))
        gd = ImageDraw.Draw(grad)
        for y in range(lh):
            c = _lerp_hex("#ffffff", "#c4b5fd", y / max(1, lh - 1))
            gd.line([(0, y), (lw, y)], fill=c + (255,))
        grad.putalpha(alpha)
        logo = grad

    lcx, lcy = 112 * SS, 168 * SS
    base = Image.alpha_composite(
        base, _glow(w, h, [lcx - 88 * SS, lcy - 88 * SS, lcx + 88 * SS, lcy + 88 * SS],
                    (124, 58, 237, 125), 30 * SS))
    if logo is not None:
        base.alpha_composite(logo, (lcx - logo.width // 2, lcy - logo.height // 2))

    # Delikatna ramka i wewnetrzny kontur.
    border = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    bd = ImageDraw.Draw(border)
    radius = 24 * SS
    bd.rounded_rectangle([SS, SS, w - SS - 1, h - SS - 1], radius - SS,
                         outline=(148, 163, 255, 46), width=SS)
    base = Image.alpha_composite(base, border)

    # Napisy (wszystkie po angielsku, statyczne).
    d = ImageDraw.Draw(base)
    f_title = _font(["seguisb.ttf", "segoeuib.ttf", "segoeui.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf"], 27 * SS)
    f_sub = _font(["seguisb.ttf", "segoeuib.ttf", "segoeui.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf"], 13 * SS)
    f_body = _font(["segoeui.ttf", "arial.ttf", "DejaVuSans.ttf"], 10 * SS)
    f_note = _font(["segoeui.ttf", "arial.ttf", "DejaVuSans.ttf"], 9 * SS)

    tx = 218 * SS
    d.text((tx, 108 * SS), "Preparing installer...", font=f_title, fill=(248, 250, 252, 255))
    d.text((tx, 158 * SS), "Jellyfish Parental Controls", font=f_sub, fill=(165, 180, 252, 255))
    d.text((tx, 190 * SS), "Extracting application files. This may take a moment.",
           font=f_body, fill=(143, 160, 196, 255))

    # Pusty tor paska postepu (wypelnienie rysuje nakladka Tcl).
    x0, x1 = BAR_X0 * SS, BAR_X1 * SS
    y0, y1 = (BAR_Y - BAR_H // 2) * SS, (BAR_Y + BAR_H // 2) * SS
    d.rounded_rectangle([x0, y0, x1, y1], radius=(BAR_H // 2) * SS,
                        fill=(16, 26, 50, 255), outline=(72, 92, 148, 150), width=SS)

    d.text((tx, 274 * SS), "This window closes automatically when setup is ready.",
           font=f_note, fill=(111, 127, 168, 255))

    # Zaokraglone rogi (przezroczyste - PyInstaller uzywa magenta jako chroma-key).
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, w - 1, h - 1], radius=radius, fill=255)
    out = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    out.paste(base, (0, 0), mask)
    out = out.resize((W, H), Image.LANCZOS)

    # Zabezpieczenie: zaden widoczny piksel nie moze miec dokladnie koloru tla
    # chroma-key (inaczej Tk zrobilby w tym miejscu przezroczysta dziure).
    key = _hex(CHROMA_HEX)
    px = out.load()
    for y in range(H):
        for x in range(W):
            r, g, b, a = px[x, y]
            if a and (r, g, b) == key:
                px[x, y] = (r, g, min(255, b + 1), a)
    return out


def main():
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "assets", "setup_splash.png")
    logo = os.path.join(ROOT, "assets", "logo.png")
    img = build_splash(logo)
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    img.save(out, "PNG", optimize=True)
    print(f"Zapisano {out} ({img.width}x{img.height}, {os.path.getsize(out) // 1024} KB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
