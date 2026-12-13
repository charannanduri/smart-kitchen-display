"""Procedural line icons, drawn supersampled so curves stay smooth in 1-bit.

Every icon is described in unit coordinates (0..1) and scales to any size,
so a 24 px forecast glyph and a 72 px hero icon share one consistent style.
"""
from __future__ import annotations

import math
from typing import Callable

from PIL import ImageDraw

from .canvas import INK, PAPER, Box, Canvas

Painter = Callable[[ImageDraw.ImageDraw, "Pen"], None]


class Pen:
    """Unit-space drawing helpers bound to a supersampled layer."""

    def __init__(self, d: ImageDraw.ImageDraw, size: float, k: int, stroke: float):
        self.d, self.size, self.k = d, size * k, k
        self.sw = stroke * k  # stroke width in layer pixels

    def p(self, x: float, y: float) -> tuple[float, float]:
        return (x * self.size, y * self.size)

    def circle(self, cx: float, cy: float, r: float, fill=INK, grow: float = 0.0) -> None:
        rr = r * self.size + grow
        x, y = self.p(cx, cy)
        if rr > 0:
            self.d.ellipse((x - rr, y - rr, x + rr, y + rr), fill=fill)

    def ring(self, cx: float, cy: float, r: float) -> None:
        self.circle(cx, cy, r, INK, grow=self.sw / 2)
        self.circle(cx, cy, r, PAPER, grow=-self.sw / 2)

    def line(self, x1: float, y1: float, x2: float, y2: float, width: float | None = None, fill=INK) -> None:
        w = self.sw if width is None else width * self.k
        a, b = self.p(x1, y1), self.p(x2, y2)
        self.d.line((a, b), fill=fill, width=max(1, round(w)))
        r = w / 2  # round caps
        for (x, y) in (a, b):
            self.d.ellipse((x - r, y - r, x + r, y + r), fill=fill)

    def rrect(self, x1: float, y1: float, x2: float, y2: float, radius: float, fill=INK, grow: float = 0.0) -> None:
        a, b = self.p(x1, y1), self.p(x2, y2)
        self.d.rounded_rectangle((a[0] - grow, a[1] - grow, b[0] + grow, b[1] + grow),
                                 radius=max(0, radius * self.size + grow), fill=fill)

    def poly(self, pts: list[tuple[float, float]], fill=INK) -> None:
        self.d.polygon([self.p(x, y) for x, y in pts], fill=fill)


# --------------------------------------------------------------------- shapes
def _cloud(pen: Pen, dx: float = 0.0, dy: float = 0.0, s: float = 1.0, filled: bool = False) -> None:
    """An outlined cloud with an opaque white interior (so it can overlap a sun)."""
    def shapes(fill, grow):
        pen.circle(dx + 0.36 * s + (1 - s) * 0.5, dy + 0.56 * s + (1 - s) * 0.5, 0.15 * s, fill, grow)
        pen.circle(dx + 0.54 * s + (1 - s) * 0.5, dy + 0.45 * s + (1 - s) * 0.5, 0.21 * s, fill, grow)
        pen.circle(dx + 0.71 * s + (1 - s) * 0.5, dy + 0.58 * s + (1 - s) * 0.5, 0.13 * s, fill, grow)
        pen.rrect(dx + 0.21 * s + (1 - s) * 0.5, dy + 0.55 * s + (1 - s) * 0.5,
                  dx + 0.84 * s + (1 - s) * 0.5, dy + 0.71 * s + (1 - s) * 0.5, 0.08 * s, fill, grow)
    shapes(INK, pen.sw / 2)
    if not filled:
        shapes(PAPER, -pen.sw / 2)


def _sun(pen: Pen, cx: float = 0.5, cy: float = 0.5, r: float = 0.19, rays: bool = True) -> None:
    if rays:
        for i in range(8):
            a = math.pi / 4 * i
            pen.line(cx + math.cos(a) * (r + 0.09), cy + math.sin(a) * (r + 0.09),
                     cx + math.cos(a) * (r + 0.19), cy + math.sin(a) * (r + 0.19))
    pen.ring(cx, cy, r)


def _moon(pen: Pen, cx: float = 0.5, cy: float = 0.5, r: float = 0.24) -> None:
    pen.circle(cx, cy, r, INK)
    pen.circle(cx + r * 0.55, cy - r * 0.35, r * 0.86, PAPER)


def _rain(pen: Pen, n: int = 3, heavy: bool = False) -> None:
    xs = [0.38, 0.53, 0.68][:n] if n <= 3 else [0.33, 0.45, 0.57, 0.69]
    for x in xs:
        pen.line(x, 0.80, x - 0.05, 0.93 if heavy else 0.90)


def _drizzle(pen: Pen) -> None:
    for x, y in [(0.38, 0.84), (0.53, 0.88), (0.68, 0.84)]:
        pen.circle(x, y, 0.028)


def _snow(pen: Pen) -> None:
    for x, y in [(0.36, 0.86), (0.52, 0.9), (0.68, 0.86)]:
        r = 0.055
        for a in (0, 60, 120):
            t = math.radians(a)
            pen.line(x - math.cos(t) * r, y - math.sin(t) * r, x + math.cos(t) * r, y + math.sin(t) * r,
                     width=max(1.0, pen.sw / pen.k * 0.7))


def _bolt(pen: Pen) -> None:
    pen.poly([(0.55, 0.66), (0.42, 0.84), (0.51, 0.84), (0.45, 0.98), (0.62, 0.77), (0.53, 0.77), (0.60, 0.66)])


def _fog(pen: Pen) -> None:
    for y, x1, x2 in [(0.80, 0.24, 0.76), (0.90, 0.32, 0.84)]:
        pen.line(x1, y, x2, y)


# -------------------------------------------------------------- WMO mapping
def _painter_for(code: int, is_day: bool) -> Painter:
    def clear(pen: Pen):
        (_sun if is_day else _moon)(pen)

    def partly(pen: Pen):
        if is_day:
            _sun(pen, 0.36, 0.36, 0.13)
        else:
            _moon(pen, 0.36, 0.34, 0.17)
        _cloud(pen, 0.06, 0.08, 0.9)

    def cloudy(pen: Pen):
        _cloud(pen, 0.0, 0.04)

    def with_precip(extra: Callable[[Pen], None], sun_peek: bool = False):
        def paint(pen: Pen):
            if sun_peek:
                if is_day:
                    _sun(pen, 0.33, 0.26, 0.11)
                else:
                    _moon(pen, 0.33, 0.25, 0.14)
            _cloud(pen, 0.0, -0.08 if not sun_peek else -0.04)
            extra(pen)
        return paint

    if code == 0:
        return clear
    if code == 1:
        return partly if False else (lambda pen: (_sun(pen, 0.5, 0.5, 0.17) if is_day else _moon(pen)))
    if code == 2:
        return partly
    if code == 3:
        return cloudy
    if code in (45, 48):
        return with_precip(_fog)
    if code in (51, 53, 55):
        return with_precip(_drizzle)
    if code in (56, 57, 66, 67):
        return with_precip(lambda pen: (_rain(pen, 2), _snow_dot(pen)))
    if code in (61, 63):
        return with_precip(_rain)
    if code == 65:
        return with_precip(lambda pen: _rain(pen, 4, True))
    if code in (80, 81, 82):
        return with_precip(_rain, sun_peek=True)
    if code in (71, 73, 75, 77):
        return with_precip(_snow)
    if code in (85, 86):
        return with_precip(_snow, sun_peek=True)
    if code in (95, 96, 99):
        return with_precip(_bolt)
    return cloudy


def _snow_dot(pen: Pen) -> None:
    pen.circle(0.70, 0.88, 0.035)


def weather_icon(c: Canvas, box: Box, code: int, is_day: bool = True, stroke: float | None = None) -> None:
    size = min(box.w, box.h)
    stroke = stroke if stroke is not None else max(2.0, size / 15)
    painter = _painter_for(int(code), is_day)
    sq = Box(box.x + (box.w - size) // 2, box.y + (box.h - size) // 2, size, size)
    c.supersample(sq, lambda d, k: painter(Pen(d, size, k, stroke)))


def glyph(c: Canvas, box: Box, name: str, stroke: float | None = None) -> None:
    """Small utility glyphs: sunrise, sunset, drop, wind, home, train."""
    size = min(box.w, box.h)
    stroke = stroke if stroke is not None else max(1.4, size / 12)

    def sunrise(pen: Pen, up: bool):
        # half sun on the horizon, three rays, and a chevron showing direction
        hy = 0.70
        pen.d.pieslice((*pen.p(0.5 - 0.26, hy - 0.26), *pen.p(0.5 + 0.26, hy + 0.26)), 180, 360, fill=INK)
        for ang in (200, 270, 340):
            t = math.radians(ang)
            pen.line(0.5 + math.cos(t) * 0.36, hy + math.sin(t) * 0.36, 0.5 + math.cos(t) * 0.48,
                     hy + math.sin(t) * 0.48)
        pen.line(0.04, hy, 0.96, hy)
        if up:
            pen.line(0.36, 0.95, 0.5, 0.83); pen.line(0.5, 0.83, 0.64, 0.95)
        else:
            pen.line(0.36, 0.83, 0.5, 0.95); pen.line(0.5, 0.95, 0.64, 0.83)

    def drop(pen: Pen):
        pen.poly([(0.5, 0.08), (0.24, 0.55), (0.76, 0.55)])
        pen.circle(0.5, 0.62, 0.26)

    def home(pen: Pen):
        pen.poly([(0.5, 0.1), (0.08, 0.48), (0.92, 0.48)])
        pen.rrect(0.2, 0.46, 0.8, 0.92, 0.02)
        pen.rrect(0.42, 0.62, 0.58, 0.92, 0.0, PAPER)

    painters = {
        "sunrise": lambda pen: sunrise(pen, True),
        "sunset": lambda pen: sunrise(pen, False),
        "drop": drop,
        "home": home,
    }
    p = painters[name]
    sq = Box(box.x + (box.w - size) // 2, box.y + (box.h - size) // 2, size, size)
    c.supersample(sq, lambda d, k: p(Pen(d, size, k, stroke)))


def moon_phase(c: Canvas, box: Box, phase: float) -> None:
    """phase: 0 new, 0.25 first quarter, 0.5 full, 0.75 last quarter."""
    size = min(box.w, box.h)
    sq = Box(box.x + (box.w - size) // 2, box.y + (box.h - size) // 2, size, size)

    def paint(d: ImageDraw.ImageDraw, k: int):
        r = size * k / 2 - k
        cx = cy = size * k / 2
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=INK)
        # lit portion drawn in PAPER, using the terminator ellipse
        # lit side: right while waxing, left while waning; the terminator is an ellipse
        # whose half-width is |cos(2*pi*phase)| of the radius.
        inner = r - 1.6 * k
        if 0.02 < phase < 0.98:
            start, end = (-90, 90) if phase < 0.5 else (90, 270)
            d.pieslice((cx - inner, cy - inner, cx + inner, cy + inner), start, end, fill=PAPER)
            tw = abs(math.cos(2 * math.pi * phase)) * inner
            fill = PAPER if 0.25 < phase < 0.75 else INK
            d.ellipse((cx - tw, cy - inner, cx + tw, cy + inner), fill=fill)
    c.supersample(sq, paint)
