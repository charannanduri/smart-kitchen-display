"""Glyph atlases: the server's fonts, pre-rasterised for the device.

The device never sees a font file. For every style a live widget uses, the server
rasterises exactly the characters it can need, with the same monochrome hinting as
the rest of the page, and ships the bitmaps. The firmware then blits glyphs, so
device-drawn text (clock, countdowns...) is pixel-identical to server-drawn text.

`Atlas.draw()` mirrors the C++ renderer line for line; previews use it so that what
you see in preview.png is what the panel will show.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from PIL import Image, ImageDraw

from .canvas import Canvas
from .theme import BLACK, Style, style as get_style


@dataclass
class Glyph:
    adv: int
    x0: int   # left bearing relative to the pen position
    y0: int   # top relative to the baseline (negative = above)
    w: int
    h: int
    off: int = 0  # offset in the atlas blob
    bits: bytes = b""


@dataclass
class Atlas:
    name: str
    style: Style
    charset: set[str] = field(default_factory=set)
    glyphs: dict[str, Glyph] = field(default_factory=dict)
    ascent: int = 0
    descent: int = 0

    def build(self) -> None:
        f = self.style.pil
        self.ascent, self.descent = f.getmetrics()
        chars = set(self.charset) | {" ", "?"}
        if self.style.upper:
            chars = {ch.upper() for ch in chars}
        feats = self.style.features
        for ch in sorted(chars):
            x0, y0, x1, y1 = f.getbbox(ch, anchor="ls", features=feats)
            w, h = max(0, x1 - x0), max(0, y1 - y0)
            adv = round(f.getlength(ch, features=feats) + self.style.tracking)
            bits = b""
            if w and h:
                # Draw ink as 1-bits on a 0 background: tobytes() then packs
                # 1 = ink, MSB first, each row padded to a whole byte.
                img = Image.new("1", (w, h), 0)
                d = ImageDraw.Draw(img)
                d.fontmode = "1"
                d.text((-x0, -y0), ch, font=f, fill=1, anchor="ls", features=feats)
                bits = img.tobytes()
            self.glyphs[ch] = Glyph(adv, x0, y0, w, h, 0, bits)

    # Mirrors firmware: render.cpp / measureText()
    def _norm(self, s: str) -> str:
        return s.upper() if self.style.upper else s

    def measure(self, s: str) -> int:
        s = self._norm(s)
        return sum(self.glyphs.get(ch, self.glyphs["?"]).adv for ch in s)

    # Mirrors firmware: render.cpp / drawText()
    def draw(self, c: Canvas, x: int, baseline: int, s: str, fill: int = BLACK) -> int:
        s = self._norm(s)
        px = c.image.load()
        pen = x
        for ch in s:
            g = self.glyphs.get(ch, self.glyphs["?"])
            if g.w and g.h:
                stride = (g.w + 7) // 8
                for row in range(g.h):
                    yy = baseline + g.y0 + row
                    if not (0 <= yy < c.height):
                        continue
                    for col in range(g.w):
                        if g.bits[row * stride + (col >> 3)] & (0x80 >> (col & 7)):
                            xx = pen + g.x0 + col
                            if 0 <= xx < c.width:
                                px[xx, yy] = fill
            pen += g.adv
        return pen - x

    def to_manifest(self, blob: bytearray) -> dict:
        table = {}
        for ch, g in self.glyphs.items():
            g.off = len(blob)
            blob.extend(g.bits)
            table[str(ord(ch))] = [g.adv, g.x0, g.y0, g.w, g.h, g.off]
        return {"asc": self.ascent, "desc": self.descent, "up": int(self.style.upper), "g": table}


class AtlasSet:
    """Collects (name -> style, charset) requests from modules, then builds once."""

    def __init__(self) -> None:
        self.atlases: dict[str, Atlas] = {}
        self._built = False

    def request(self, name: str, style: str | Style, chars: str) -> Atlas:
        st = get_style(style)
        a = self.atlases.get(name)
        if a is None:
            a = self.atlases[name] = Atlas(name, st)
        elif a.style != st:
            raise ValueError(f"live font {name!r} requested with two different styles")
        before = len(a.charset)
        a.charset |= set(chars)
        if len(a.charset) != before:
            self._built = False
        return a

    def build(self) -> None:
        if not self._built:
            for a in self.atlases.values():
                a.glyphs.clear()
                a.build()
            self._built = True

    def __getitem__(self, name: str) -> Atlas:
        self.build()
        return self.atlases[name]
