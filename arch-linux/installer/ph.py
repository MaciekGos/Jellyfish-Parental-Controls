"""Phosphor Icons dla instalatora (samodzielne - NIE importuje paths.py,
który przy imporcie tworzy foldery w Program Files)."""
import json
import os
import sys

_WEIGHTS = {"regular": "Phosphor.ttf", "bold": "Phosphor-Bold.ttf", "fill": "Phosphor-Fill.ttf"}
_SS = 4
_map = None
_fonts = {}
_pil = {}


def fonts_dir() -> str:
    here = os.path.dirname(os.path.abspath(__file__))
    cands = [
        os.path.join(getattr(sys, "_MEIPASS", ""), "assets", "fonts"),
        os.path.join(here, "assets", "fonts"),
        os.path.join(os.path.dirname(here), "assets", "fonts"),
    ]
    for c in cands:
        if os.path.isfile(os.path.join(c, "phosphor_map.json")):
            return c
    return cands[-1]


def _load_map():
    global _map
    if _map is None:
        try:
            with open(os.path.join(fonts_dir(), "phosphor_map.json"), encoding="utf-8") as f:
                _map = json.load(f)
        except Exception:
            _map = {}
    return _map


def _font(weight, px):
    from PIL import ImageFont
    k = (weight, px)
    if k not in _fonts:
        _fonts[k] = ImageFont.truetype(os.path.join(fonts_dir(), _WEIGHTS[weight]), px)
    return _fonts[k]


def pil(name, size=20, color="#ffffff", weight="regular"):
    k = (name, size, color, weight)
    if k in _pil:
        return _pil[k]
    cp = _load_map().get(name)
    if cp is None:
        return None
    from PIL import Image, ImageDraw
    big = size * _SS
    img = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    ImageDraw.Draw(img).text((big / 2, big / 2), chr(cp), font=_font(weight, big),
                             fill=color, anchor="mm")
    img = img.resize((size, size), Image.LANCZOS)
    _pil[k] = img
    return img
