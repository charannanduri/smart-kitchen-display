"""A small drawing toolkit tuned for crisp 1-bit output.

Text is rasterised with FreeType's monochrome hinter (no anti-aliasing), so what
you see in the preview PNG is exactly what lands on the e-paper. Shapes that need
smooth curves (icons, pills) are drawn 4x supersampled and thresholded.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Iterable

from PIL import Image, ImageChops, ImageDraw

from .theme import BLACK, CARD_RADIUS, CARD_STROKE, WHITE, Style, style

ELLIPSIS = "…"
INK = (0, 255)       # opaque black, for supersampled painters
PAPER = (255, 255)   # opaque white


def ink(v: int | None):
    if v is None:
        return None
    return INK if v == BLACK else PAPER


@dataclass(frozen=True)
class Box:
    x: int
    y: int
    w: int
    h: int

    @property
    def r(self) -> int:
        return self.x + self.w

    @property
    def b(self) -> int:
        return self.y + self.h

    @property
    def cx(self) -> int:
        return self.x + self.w // 2

    @property
    def cy(self) -> int:
        return self.y + self.h // 2

    def inset(self, dx: int = 0, dy: int | None = None) -> "Box":
        dy = dx if dy is None else dy
        return Box(self.x + dx, self.y + dy, max(0, self.w - 2 * dx), max(0, self.h - 2 * dy))

    def take_top(self, h: int, gap: int = 0) -> tuple["Box", "Box"]:
        """Split off `h` px from the top; returns (top, rest)."""
        h = min(h, self.h)
        return Box(self.x, self.y, self.w, h), Box(self.x, self.y + h + gap, self.w, max(0, self.h - h - gap))

    def take_left(self, w: int, gap: int = 0) -> tuple["Box", "Box"]:
        w = min(w, self.w)
        return Box(self.x, self.y, w, self.h), Box(self.x + w + gap, self.y, max(0, self.w - w - gap), self.h)

    def take_right(self, w: int, gap: int = 0) -> tuple["Box", "Box"]:
        w = min(w, self.w)
        return Box(self.r - w, self.y, w, self.h), Box(self.x, self.y, max(0, self.w - w - gap), self.h)

    def tuple(self) -> tuple[int, int, int, int]:
        return (self.x, self.y, self.r - 1, self.b - 1)


class Canvas:
    def __init__(self, width: int, height: int):
        self.width, self.height = width, height
        self.image = Image.new("L", (width, height), WHITE)
        self.draw = ImageDraw.Draw(self.image)
        self.draw.fontmode = "1"  # monochrome, hinted glyphs

    # ------------------------------------------------------------------ text
    @staticmethod
    def _prep(s: str, st: Style) -> str:
        return s.upper() if st.upper else s

    def measure(self, s: str, st: str | Style) -> int:
        st = style(st)
        s = self._prep(s, st)
        if not s:
            return 0
        f = st.pil
        if st.tracking:
            return round(sum(f.getlength(ch) for ch in s) + st.tracking * (len(s) - 1))
        return round(f.getlength(s, features=st.features))

    def ascent(self, st: str | Style) -> int:
        return style(st).pil.getmetrics()[0]

    def cap_height(self, st: str | Style) -> int:
        st = style(st)
        bb = st.pil.getbbox("H", anchor="ls")
        return -bb[1]

    def x_height(self, st: str | Style) -> int:
        st = style(st)
        bb = st.pil.getbbox("x", anchor="ls")
        return -bb[1]

    def fit(self, s: str, st: str | Style, max_width: int) -> str:
        """Truncate with an ellipsis so the text fits in max_width."""
        st = style(st)
        if self.measure(s, st) <= max_width:
            return s
        lo, hi = 0, len(s)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if self.measure(s[:mid].rstrip(" ,.;:–-") + ELLIPSIS, st) <= max_width:
                lo = mid
            else:
                hi = mid - 1
        return (s[:lo].rstrip(" ,.;:–-") + ELLIPSIS) if lo else ""

    def wrap(self, s: str, st: str | Style, width: int, max_lines: int = 99) -> list[str]:
        st = style(st)
        words, lines, cur = s.split(), [], ""
        for i, w in enumerate(words):
            trial = f"{cur} {w}".strip()
            if self.measure(trial, st) <= width:
                cur = trial
                continue
            if cur:
                lines.append(cur)
            cur = w
            if len(lines) == max_lines:
                break
        if cur and len(lines) < max_lines:
            lines.append(cur)
        consumed = " ".join(lines)
        if len(consumed) < len(" ".join(words)) and lines:
            lines[-1] = self.fit(lines[-1] + " " + " ".join(words)[len(consumed):].strip(), st, width)
        return lines

    def text(
        self,
        x: float,
        y: float,
        s: str,
        st: str | Style,
        *,
        anchor: str = "ls",
        fill: int = BLACK,
        max_width: int | None = None,
    ) -> int:
        """Draw text. `anchor` uses PIL's two-letter anchors (l/m/r + a/t/m/s/b/d).

        Returns the drawn width in px.
        """
        st = style(st)
        s = self._prep(s, st)
        if max_width is not None:
            s = self.fit(s, st, max_width)
        if not s:
            return 0
        width = self.measure(s, st)
        h_anchor, v_anchor = anchor[0], anchor[1]
        if not st.tracking:
            self.draw.text((round(x), round(y)), s, font=st.pil, fill=fill, anchor=anchor, features=st.features)
            return width
        # Tracked text: lay out glyph by glyph.
        if h_anchor == "m":
            x -= width / 2
        elif h_anchor == "r":
            x -= width
        f = st.pil
        for ch in s:
            self.draw.text((round(x), round(y)), ch, font=f, fill=fill, anchor="l" + v_anchor)
            x += f.getlength(ch) + st.tracking
        return width

    def lines(self, x: int, y: int, lines: Iterable[str], st: str | Style, leading: int, **kw) -> int:
        """Draw lines starting with the first baseline at y; returns the last baseline."""
        for i, ln in enumerate(lines):
            self.text(x, y + i * leading, ln, st, **kw)
        return y + (max(0, len(list(lines)) - 1)) * leading

    # ---------------------------------------------------------------- shapes
    def hline(self, x1: int, x2: int, y: int, weight: int = 1, fill: int = BLACK) -> None:
        self.draw.rectangle((x1, y, x2 - 1, y + weight - 1), fill=fill)

    def vline(self, x: int, y1: int, y2: int, weight: int = 1, fill: int = BLACK) -> None:
        self.draw.rectangle((x, y1, x + weight - 1, y2 - 1), fill=fill)

    def dotted_hline(self, x1: int, x2: int, y: int, step: int = 3, fill: int = BLACK) -> None:
        for x in range(x1, x2, step):
            self.draw.point((x, y), fill=fill)

    def rect(self, box: Box, fill: int | None = BLACK, outline: int | None = None, width: int = 1) -> None:
        self.draw.rectangle(box.tuple(), fill=fill, outline=outline, width=width)

    def rounded(self, box: Box, radius: int, fill: int | None = BLACK, outline: int | None = None,
                width: int = 1) -> None:
        def paint(d: ImageDraw.ImageDraw, k: int) -> None:
            d.rounded_rectangle((0, 0, box.w * k - 1, box.h * k - 1), radius=radius * k, fill=ink(fill),
                                outline=ink(outline), width=width * k)
        self.supersample(box, paint)

    def pattern(self, box: Box, density: float) -> None:
        """Fill with an ordered-dither 'grey' (0 = white, 1 = black)."""
        bayer = [[0, 8, 2, 10], [12, 4, 14, 6], [3, 11, 1, 9], [15, 7, 13, 5]]
        thresh = density * 16
        px = self.image.load()
        for yy in range(box.y, box.b):
            row = bayer[yy % 4]
            for xx in range(box.x, box.r):
                if row[xx % 4] < thresh:
                    px[xx, yy] = BLACK

    def card(self, box: Box, *, fill: int = WHITE, outline: int | None = BLACK, radius: int = CARD_RADIUS,
             stroke: int = CARD_STROKE) -> None:
        """The basic surface: a rounded rectangle, like a tile in Apple's Home app."""
        self.rounded(box, radius, fill=fill, outline=outline, width=stroke)

    def capsule(self, box: Box, *, fill: int | None = BLACK, outline: int | None = None, width: int = 2) -> None:
        self.rounded(box, box.h // 2, fill=fill, outline=outline, width=width)

    def badge(self, x: int, baseline: int, s: str, st: str | Style = "caption", *, pad_x: int = 7,
              pad_y: int = 4, radius: int | None = None, anchor: str = "l", invert: bool = True,
              min_w: int = 0) -> Box:
        """A capsule with knocked-out text, vertically centred on the cap height.

        Returns the capsule's box. `min_w` gives a run of badges one width, text centred.
        """
        st = style(st)
        tw = self.measure(s, st)
        w = max(min_w, tw + 2 * pad_x)
        cap = self.cap_height(st)
        h = cap + 2 * pad_y + 1
        radius = h // 2 if radius is None else radius
        if anchor == "r":
            x -= w
        elif anchor == "m":
            x -= w // 2
        box = Box(int(x), baseline - cap - pad_y, w, h)
        tx = box.x + (w - tw) // 2
        if invert:
            self.rounded(box, radius, fill=BLACK)
            self.text(tx, baseline, s, st, fill=WHITE)
        else:
            self.rounded(box, radius, fill=WHITE, outline=BLACK, width=2)
            self.text(tx, baseline, s, st, fill=BLACK)
        return box

    # ------------------------------------------------------------- compositing
    def supersample(self, box: Box, painter: Callable[[ImageDraw.ImageDraw, int], None], *, scale: int = 4) -> None:
        """Paint at `scale`x resolution, downsample, threshold and composite onto the canvas.

        The painter receives (draw, k) on a transparent "LA" layer; it multiplies its
        coordinates by k and paints with INK (black) or PAPER (opaque white).
        Unpainted pixels leave the canvas untouched.
        """
        if box.w <= 0 or box.h <= 0:
            return
        big = Image.new("LA", (box.w * scale, box.h * scale), (255, 0))
        painter(ImageDraw.Draw(big), scale)
        small = big.resize((box.w, box.h), Image.Resampling.BOX)
        lum, alpha = small.split()
        mask = alpha.point(lambda v: 255 if v >= 128 else 0)
        ink_img = lum.point(lambda v: 0 if v < 128 else 255)
        self.image.paste(ink_img, (box.x, box.y), mask)

    def blit_dark(self, img: Image.Image, xy: tuple[int, int]) -> None:
        x, y = xy
        region = self.image.crop((x, y, x + img.width, y + img.height))
        self.image.paste(ImageChops.darker(region, img.convert("L")), (x, y))

    def invert(self, box: Box) -> None:
        region = self.image.crop((box.x, box.y, box.r, box.b))
        self.image.paste(ImageChops.invert(region), (box.x, box.y))

    def clear(self, box: Box, fill: int = WHITE) -> None:
        self.draw.rectangle(box.tuple(), fill=fill)

    # ----------------------------------------------------------------- output
    def to_1bit(self) -> Image.Image:
        return self.image.point(lambda v: 255 if v >= 128 else 0).convert("1", dither=Image.Dither.NONE)
