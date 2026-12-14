"""Filled symbols in the spirit of Apple's SF Symbols, drawn procedurally.

Every symbol is described in unit coordinates (0..1 of its square) and drawn 4x
supersampled, so curves stay smooth in 1-bit at any size: a 16 px card-header
icon and a 72 px hero weather icon share one consistent style. Where shapes
overlap (sun behind a cloud, a bolt under a cloud) a thin white gap separates
them, as SF Symbols do.

    weather_icon(c, box, wmo_code, is_day)
    symbol(c, box, "tram" | "calendar" | "house" | "sportscourt" | "newspaper" |
                   "sunrise" | "sunset" | "drop" | "wind" | "warning" | "clock" |
                   "moon" | "sun" | "cloud" | "uv" | "thermometer" | "umbrella" |
                   "tshirt" | "car" | "rings" | "sparkles" | "check" | "ellipsis" | "bell")
    compass(c, box, wind_from_degrees)
    moon_phase(c, box, phase)
"""
from __future__ import annotations

import math
from typing import Callable

from PIL import ImageDraw

from .canvas import INK, PAPER, Box, Canvas

Painter = Callable[["Pen"], None]


class Pen:
    """Unit-space drawing helpers bound to a supersampled layer. Widths are in units too."""

    def __init__(self, d: ImageDraw.ImageDraw, size: float, k: int):
        self.d, self.S, self.k = d, size * k, k

    def p(self, x: float, y: float) -> tuple[float, float]:
        return (x * self.S, y * self.S)

    def circle(self, cx: float, cy: float, r: float, fill=INK, grow: float = 0.0) -> None:
        rr = (r + grow) * self.S
        x, y = self.p(cx, cy)
        if rr > 0:
            self.d.ellipse((x - rr, y - rr, x + rr, y + rr), fill=fill)

    def line(self, x1: float, y1: float, x2: float, y2: float, w: float, fill=INK) -> None:
        a, b = self.p(x1, y1), self.p(x2, y2)
        ww = w * self.S
        self.d.line((a, b), fill=fill, width=max(1, round(ww)))
        r = ww / 2  # round caps
        for (x, y) in (a, b):
            self.d.ellipse((x - r, y - r, x + r, y + r), fill=fill)

    def polyline(self, pts: list[tuple[float, float]], w: float, fill=INK) -> None:
        for a, b in zip(pts, pts[1:]):
            self.line(*a, *b, w, fill)

    def rrect(self, x1: float, y1: float, x2: float, y2: float, r: float, fill=INK, grow: float = 0.0) -> None:
        g = grow * self.S
        a, b = self.p(x1, y1), self.p(x2, y2)
        self.d.rounded_rectangle((a[0] - g, a[1] - g, b[0] + g, b[1] + g), radius=max(0, r * self.S + g),
                                 fill=fill)

    def poly(self, pts: list[tuple[float, float]], fill=INK, grow: float = 0.0) -> None:
        if grow > 0:  # outset by stroking every edge with round joins
            self.polyline(pts + pts[:1], 2 * grow, fill)
        self.d.polygon([self.p(x, y) for x, y in pts], fill=fill)

    def arc(self, cx: float, cy: float, r: float, start: float, end: float, w: float, fill=INK) -> None:
        x, y = self.p(cx, cy)
        rr = r * self.S
        self.d.arc((x - rr, y - rr, x + rr, y + rr), start, end, fill=fill, width=max(1, round(w * self.S)))


# ----------------------------------------------------------------- weather parts
_CLOUD = [(0.30, 0.62, 0.16), (0.49, 0.45, 0.23), (0.68, 0.60, 0.18)]


def cloud(pen: Pen, cx: float = 0.5, cy: float = 0.5, s: float = 1.0, fill=INK, grow: float = 0.0) -> None:
    """cloud.fill: three lobes on a flat base. Spans x .14-.86, y .22-.78 at s=1."""
    t = lambda x, y: (cx + (x - 0.5) * s, cy + (y - 0.5) * s)
    for x, y, r in _CLOUD:
        pen.circle(*t(x, y), r * s, fill, grow)
    pen.rrect(*t(0.30, 0.55), *t(0.68, 0.78), 0, fill, grow)


def cut_cloud(pen: Pen, cx: float, cy: float, s: float, gap: float = 0.05) -> None:
    """A cloud in front of something, separated from it by a white gap."""
    cloud(pen, cx, cy, s, PAPER, gap)
    cloud(pen, cx, cy, s)


def sun(pen: Pen, cx: float = 0.5, cy: float = 0.5, r: float = 0.19, w: float = 0.075) -> None:
    pen.circle(cx, cy, r)
    for i in range(8):
        a = math.pi / 4 * i
        r1, r2 = r + 0.085 * (r / 0.19) + 0.01, r + 0.2 * (r / 0.19)
        pen.line(cx + math.cos(a) * r1, cy + math.sin(a) * r1, cx + math.cos(a) * r2, cy + math.sin(a) * r2, w)


def moon(pen: Pen, cx: float = 0.5, cy: float = 0.5, r: float = 0.33) -> None:
    pen.circle(cx, cy, r)
    pen.circle(cx + r * 0.45, cy - r * 0.32, r * 0.80, PAPER)


def _drops(pen: Pen, heavy: bool = False) -> None:
    xs = [0.30, 0.44, 0.58, 0.72] if heavy else [0.36, 0.52, 0.68]
    for x in xs:
        pen.line(x, 0.70, x - 0.06, 0.92 if heavy else 0.88, 0.07)


def _drizzle(pen: Pen) -> None:
    for x, y in [(0.36, 0.72), (0.52, 0.76), (0.68, 0.72), (0.44, 0.89), (0.60, 0.89)]:
        pen.circle(x, y, 0.04)


def _flake(pen: Pen, x: float, y: float, r: float = 0.065) -> None:
    for a in (90, 30, 150):
        t = math.radians(a)
        pen.line(x - math.cos(t) * r, y - math.sin(t) * r, x + math.cos(t) * r, y + math.sin(t) * r, 0.042)


def _snow(pen: Pen) -> None:
    for x, y in [(0.34, 0.75), (0.66, 0.75), (0.50, 0.89)]:
        _flake(pen, x, y)


def _sleet(pen: Pen) -> None:
    for x in (0.38, 0.64):
        pen.line(x, 0.70, x - 0.05, 0.86, 0.07)
    _flake(pen, 0.52, 0.89, 0.055)


def _bolt(pen: Pen) -> None:
    pts = [(0.55, 0.50), (0.40, 0.74), (0.50, 0.74), (0.44, 0.96), (0.65, 0.66), (0.54, 0.66), (0.61, 0.50)]
    pen.poly(pts, PAPER, grow=0.045)
    pen.poly(pts)


def _fog(pen: Pen) -> None:
    pen.line(0.20, 0.73, 0.74, 0.73, 0.07)
    pen.line(0.30, 0.87, 0.84, 0.87, 0.07)


def _precip(extra: Painter, front: bool = False) -> Painter:
    def paint(pen: Pen):
        if front:          # the bolt overlaps the cloud, so draw the cloud first
            cloud(pen, 0.5, 0.36, 0.82)
            extra(pen)
        else:
            extra(pen)
            cloud(pen, 0.5, 0.36, 0.82)
    return paint


def _painter_for(code: int, is_day: bool) -> Painter:
    def clear(pen: Pen):
        sun(pen) if is_day else moon(pen)

    def partly(pen: Pen):
        if is_day:
            sun(pen, 0.35, 0.35, 0.14, 0.06)
        else:
            moon(pen, 0.37, 0.37, 0.22)
        cut_cloud(pen, 0.57, 0.60, 0.74)

    if code in (0, 1):
        return clear
    if code == 2:
        return partly
    if code == 3:
        return lambda pen: cloud(pen)
    if code in (45, 48):
        return _precip(_fog)
    if code in (51, 53, 55):
        return _precip(_drizzle)
    if code in (56, 57, 66, 67):
        return _precip(_sleet)
    if code in (61, 63, 80, 81):
        return _precip(_drops)
    if code in (65, 82):
        return _precip(lambda pen: _drops(pen, heavy=True))
    if code in (71, 73, 75, 77, 85, 86):
        return _precip(_snow)
    if code in (95, 96, 99):
        return _precip(_bolt, front=True)
    return lambda pen: cloud(pen)


# --------------------------------------------------------------------- symbols
def _house(pen: Pen):
    pen.poly([(0.5, 0.08), (0.06, 0.48), (0.94, 0.48)], grow=0.02)
    pen.rrect(0.18, 0.42, 0.82, 0.90, 0.05)
    pen.rrect(0.42, 0.60, 0.58, 0.90, 0.03, PAPER)


def _tram(pen: Pen):
    pen.rrect(0.22, 0.06, 0.78, 0.74, 0.13)
    pen.rrect(0.30, 0.16, 0.70, 0.40, 0.04, PAPER)
    pen.circle(0.36, 0.59, 0.05, PAPER)
    pen.circle(0.64, 0.59, 0.05, PAPER)
    pen.line(0.36, 0.80, 0.27, 0.94, 0.075)
    pen.line(0.64, 0.80, 0.73, 0.94, 0.075)


def _calendar(pen: Pen):
    pen.rrect(0.08, 0.14, 0.92, 0.90, 0.14)
    pen.rrect(0.17, 0.37, 0.83, 0.81, 0.05, PAPER)
    for x in (0.32, 0.50, 0.68):
        for y in (0.50, 0.68):
            pen.circle(x, y, 0.05)


def _ball(pen: Pen):  # basketball.fill
    pen.circle(0.5, 0.5, 0.44)
    pen.line(0.5, 0.08, 0.5, 0.92, 0.055, PAPER)
    pen.line(0.08, 0.5, 0.92, 0.5, 0.055, PAPER)
    pen.arc(-0.02, 0.5, 0.36, -60, 60, 0.055, PAPER)
    pen.arc(1.02, 0.5, 0.36, 120, 240, 0.055, PAPER)


def _newspaper(pen: Pen):
    pen.rrect(0.08, 0.14, 0.92, 0.86, 0.11)
    pen.rrect(0.19, 0.26, 0.46, 0.50, 0.03, PAPER)
    for y in (0.31, 0.45):
        pen.line(0.56, y, 0.80, y, 0.06, PAPER)
    for y in (0.62, 0.74):
        pen.line(0.20, y, 0.80, y, 0.06, PAPER)


def _horizon(pen: Pen, up: bool):
    cx, cy, r = 0.5, 0.62, 0.21
    x, y = pen.p(cx, cy)
    rr = r * pen.S
    pen.d.pieslice((x - rr, y - rr, x + rr, y + rr), 180, 360, fill=INK)
    for ang in (195, 235, 270, 305, 345):
        t = math.radians(ang)
        pen.line(cx + math.cos(t) * 0.29, cy + math.sin(t) * 0.29, cx + math.cos(t) * 0.40,
                 cy + math.sin(t) * 0.40, 0.065)
    pen.line(0.06, 0.70, 0.94, 0.70, 0.075)
    if up:
        pen.polyline([(0.37, 0.95), (0.5, 0.83), (0.63, 0.95)], 0.07)
    else:
        pen.polyline([(0.37, 0.83), (0.5, 0.95), (0.63, 0.83)], 0.07)


def _drop(pen: Pen):
    pen.poly([(0.5, 0.06), (0.25, 0.56), (0.75, 0.56)])
    pen.circle(0.5, 0.63, 0.25)


def _wind(pen: Pen):
    pen.line(0.08, 0.36, 0.64, 0.36, 0.075)
    pen.arc(0.64, 0.25, 0.11, 200, 90, 0.075)
    pen.line(0.08, 0.56, 0.84, 0.56, 0.075)
    pen.line(0.08, 0.76, 0.54, 0.76, 0.075)
    pen.arc(0.54, 0.87, 0.11, 270, 160, 0.075)


def _warning(pen: Pen):
    pen.poly([(0.5, 0.12), (0.09, 0.86), (0.91, 0.86)], grow=0.06)
    pen.rrect(0.455, 0.36, 0.545, 0.64, 0.045, PAPER)
    pen.circle(0.5, 0.75, 0.05, PAPER)


def _clock(pen: Pen):
    pen.circle(0.5, 0.5, 0.42)
    pen.line(0.5, 0.5, 0.5, 0.24, 0.075, PAPER)
    pen.line(0.5, 0.5, 0.68, 0.60, 0.075, PAPER)


def _thermometer(pen: Pen):
    pen.rrect(0.38, 0.06, 0.62, 0.66, 0.12)
    pen.circle(0.5, 0.75, 0.19)
    pen.line(0.5, 0.30, 0.5, 0.74, 0.07, PAPER)
    pen.circle(0.5, 0.75, 0.08, PAPER)
    pen.circle(0.5, 0.75, 0.05)
    pen.line(0.5, 0.40, 0.5, 0.74, 0.05)


def _umbrella(pen: Pen):
    cx, cy, r = 0.5, 0.50, 0.44
    x, y = pen.p(cx, cy)
    rr = r * pen.S
    pen.d.pieslice((x - rr, y - rr, x + rr, y + rr), 180, 360, fill=INK)
    for sx in (0.28, 0.72):
        pen.circle(sx, cy + 0.01, 0.11, PAPER)
    pen.line(0.5, 0.46, 0.5, 0.80, 0.075)
    pen.arc(0.40, 0.80, 0.10, 0, 180, 0.075)


def _tshirt(pen: Pen):
    pen.poly([(0.35, 0.15), (0.43, 0.15), (0.5, 0.23), (0.57, 0.15), (0.65, 0.15), (0.93, 0.34), (0.83, 0.51),
              (0.74, 0.45), (0.74, 0.87), (0.26, 0.87), (0.26, 0.45), (0.17, 0.51), (0.07, 0.34)], grow=0.02)


def _car(pen: Pen):  # car.fill, seen from the front
    pen.poly([(0.21, 0.48), (0.30, 0.20), (0.70, 0.20), (0.79, 0.48)], grow=0.03)
    pen.rrect(0.08, 0.44, 0.92, 0.76, 0.10)
    pen.poly([(0.29, 0.44), (0.35, 0.28), (0.65, 0.28), (0.71, 0.44)], PAPER)
    pen.circle(0.23, 0.60, 0.065, PAPER)
    pen.circle(0.77, 0.60, 0.065, PAPER)
    pen.rrect(0.39, 0.585, 0.61, 0.625, 0.02, PAPER)
    pen.rrect(0.13, 0.70, 0.31, 0.90, 0.06)
    pen.rrect(0.69, 0.70, 0.87, 0.90, 0.06)


def _rings(pen: Pen):  # activity rings
    for r, sweep in ((0.47, 300), (0.30, 250)):
        pen.arc(0.5, 0.5, r, -90, -90 + sweep, 0.13)
        a = math.radians(-90 + sweep)
        pen.circle(0.5 + math.cos(a) * (r - 0.065), 0.5 + math.sin(a) * (r - 0.065), 0.065)
        pen.circle(0.5, 0.5 - r + 0.065, 0.065)
    pen.circle(0.5, 0.5, 0.10)


def _star4(pen: Pen, cx: float, cy: float, r: float, waist: float = 0.30):
    pts = []
    for i in range(16):
        a = math.pi / 8 * i - math.pi / 2
        rr = r if i % 4 == 0 else (r * waist if i % 4 == 2 else r * (waist + 0.16))
        pts.append((cx + math.cos(a) * rr, cy + math.sin(a) * rr))
    pen.poly(pts)


def _sparkles(pen: Pen):
    _star4(pen, 0.40, 0.58, 0.40)
    _star4(pen, 0.80, 0.19, 0.18)


def _check(pen: Pen):
    pen.circle(0.5, 0.5, 0.45)
    pen.polyline([(0.29, 0.52), (0.44, 0.67), (0.72, 0.36)], 0.09, PAPER)


def _ellipsis(pen: Pen):
    pen.circle(0.5, 0.5, 0.45)
    for x in (0.30, 0.5, 0.70):
        pen.circle(x, 0.5, 0.065, PAPER)


def _bell(pen: Pen):
    pen.circle(0.5, 0.10, 0.07)
    pen.poly([(0.22, 0.70), (0.26, 0.40), (0.36, 0.20), (0.5, 0.15), (0.64, 0.20), (0.74, 0.40), (0.78, 0.70),
              (0.88, 0.78), (0.12, 0.78)], grow=0.03)
    pen.circle(0.5, 0.86, 0.09)


SYMBOLS: dict[str, Painter] = {
    "house": _house,
    "thermometer": _thermometer,
    "umbrella": _umbrella,
    "tshirt": _tshirt,
    "car": _car,
    "rings": _rings,
    "sparkles": _sparkles,
    "check": _check,
    "ellipsis": _ellipsis,
    "bell": _bell,
    "tram": _tram,
    "calendar": _calendar,
    "sportscourt": _ball,
    "basketball": _ball,
    "newspaper": _newspaper,
    "sunrise": lambda pen: _horizon(pen, True),
    "sunset": lambda pen: _horizon(pen, False),
    "drop": _drop,
    "wind": _wind,
    "warning": _warning,
    "clock": _clock,
    "moon": lambda pen: moon(pen),
    "sun": lambda pen: sun(pen),
    "uv": lambda pen: sun(pen),
    "cloud": lambda pen: cloud(pen),
}


def _square(box: Box) -> tuple[Box, int]:
    size = min(box.w, box.h)
    return Box(box.x + (box.w - size) // 2, box.y + (box.h - size) // 2, size, size), size


def weather_icon(c: Canvas, box: Box, code: int, is_day: bool = True) -> None:
    painter = _painter_for(int(code), is_day)
    sq, size = _square(box)
    c.supersample(sq, lambda d, k: painter(Pen(d, size, k)))


def symbol(c: Canvas, box: Box, name: str, fill: int = 0) -> None:
    """Draw a symbol in black, or in white (fill=255) on a dark surface."""
    painter = SYMBOLS[name]
    sq, size = _square(box)
    if fill == 0:
        c.supersample(sq, lambda d, k: painter(Pen(d, size, k)))
        return
    tmp = Canvas(size, size)
    tmp.supersample(Box(0, 0, size, size), lambda d, k: painter(Pen(d, size, k)))
    mask = tmp.image.point(lambda v: 255 if v < 128 else 0)
    c.image.paste(fill, (sq.x, sq.y, sq.r, sq.b), mask)


glyph = symbol  # backwards compatible name


def compass(c: Canvas, box: Box, from_deg: float) -> None:
    """A wind compass: a ring with ticks, N at the top, and an arrow along the wind's path."""
    sq, size = _square(box)

    def paint(d: ImageDraw.ImageDraw, k: int):
        pen = Pen(d, size, k)
        pen.arc(0.5, 0.5, 0.48, 0, 360, 0.035)
        for i in range(1, 12):
            a = math.radians(i * 30 - 90)
            r1 = 0.36 if i % 3 == 0 else 0.40
            pen.line(0.5 + math.cos(a) * r1, 0.5 + math.sin(a) * r1, 0.5 + math.cos(a) * 0.45,
                     0.5 + math.sin(a) * 0.45, 0.03)
        to = math.radians(from_deg + 180 - 90)  # meteorological direction is where it comes FROM
        ux, uy = math.cos(to), math.sin(to)
        px, py = -uy, ux
        tip = (0.5 + ux * 0.27, 0.5 + uy * 0.27)
        tail = (0.5 - ux * 0.27, 0.5 - uy * 0.27)
        pen.line(*tail, tip[0] - ux * 0.06, tip[1] - uy * 0.06, 0.06)
        pen.poly([(tip[0] + ux * 0.04, tip[1] + uy * 0.04),
                  (tip[0] - ux * 0.13 + px * 0.10, tip[1] - uy * 0.13 + py * 0.10),
                  (tip[0] - ux * 0.13 - px * 0.10, tip[1] - uy * 0.13 - py * 0.10)])
        pen.circle(*tail, 0.055)

    c.supersample(sq, paint)
    c.text(sq.cx, sq.y + max(11, size // 6) + 1, "N", "caption", anchor="ms")


def moon_phase(c: Canvas, box: Box, phase: float) -> None:
    """phase: 0 new, 0.25 first quarter, 0.5 full, 0.75 last quarter."""
    sq, size = _square(box)

    def paint(d: ImageDraw.ImageDraw, k: int):
        r = size * k / 2 - k
        cx = cy = size * k / 2
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=INK)
        # the lit part in PAPER: a half disc plus/minus the terminator ellipse,
        # whose half-width is |cos(2*pi*phase)| of the radius
        inner = r - 1.8 * k
        if 0.02 < phase < 0.98:
            start, end = (-90, 90) if phase < 0.5 else (90, 270)
            d.pieslice((cx - inner, cy - inner, cx + inner, cy + inner), start, end, fill=PAPER)
            tw = abs(math.cos(2 * math.pi * phase)) * inner
            fill = PAPER if 0.25 < phase < 0.75 else INK
            d.ellipse((cx - tw, cy - inner, cx + tw, cy + inner), fill=fill)
    c.supersample(sq, paint)
