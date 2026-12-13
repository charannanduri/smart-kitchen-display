"""Typography and spacing for a 1-bit e-paper canvas.

Everything visual that a module might want to tweak lives here, so modules ask for
a *named style* ("label", "body", "display"...) instead of picking fonts and sizes.
Changing the look of the whole dashboard is then a one-file edit.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path

from PIL import ImageFont, features

FONT_DIR = Path(__file__).resolve().parent.parent / "assets" / "fonts"

SERIF = "InstrumentSerif-Regular.ttf"
SERIF_ITALIC = "InstrumentSerif-Italic.ttf"
SANS = "Inter[opsz,wght].ttf"  # variable: opsz 14..32, wght 100..900

HAS_RAQM = features.check("raqm")
LAYOUT = ImageFont.Layout.RAQM if HAS_RAQM else ImageFont.Layout.BASIC

BLACK = 0
WHITE = 255


@dataclass(frozen=True)
class Style:
    font: str
    size: int
    weight: int = 400          # only used by variable fonts
    tracking: float = 0.0      # extra px between letters
    upper: bool = False
    tabular: bool = False      # tabular figures (needs raqm)

    def with_(self, **kw) -> "Style":
        return replace(self, **kw)

    @property
    def pil(self) -> ImageFont.FreeTypeFont:
        return _load(self.font, self.size, self.weight)

    @property
    def features(self) -> list[str] | None:
        if not HAS_RAQM:
            return None
        return ["tnum"] if self.tabular else None


@lru_cache(maxsize=256)
def _load(font: str, size: int, weight: int) -> ImageFont.FreeTypeFont:
    f = ImageFont.truetype(str(FONT_DIR / font), size, layout_engine=LAYOUT)
    try:
        axes = f.get_variation_axes()
    except (OSError, AttributeError):
        axes = []
    if axes:
        vals = []
        for ax in axes:
            name = ax.get("name", b"")
            name = name.decode() if isinstance(name, bytes) else str(name)
            if name.lower().startswith("optical") or name.lower() == "opsz":
                vals.append(max(ax["minimum"], min(ax["maximum"], size)))
            elif name.lower() == "weight" or name.lower() == "wght":
                vals.append(max(ax["minimum"], min(ax["maximum"], weight)))
            else:
                vals.append(ax["default"])
        f.set_variation_by_axes(vals)
    return f


# ---------------------------------------------------------------------------
# The type scale. Sizes are chosen for a 7.5" 800x480 panel viewed from ~2 m.
# ---------------------------------------------------------------------------
STYLES: dict[str, Style] = {
    # Serif display faces (Instrument Serif): the "editorial" voice
    "clock": Style(SERIF, 142),
    "display": Style(SERIF, 72),
    "display_sm": Style(SERIF, 52),
    "headline": Style(SERIF, 34),
    "title": Style(SERIF, 26),
    "date": Style(SERIF_ITALIC, 29),
    "italic": Style(SERIF_ITALIC, 21),
    "italic_sm": Style(SERIF_ITALIC, 18),
    # Sans (Inter): the "data" voice
    "label": Style(SANS, 12, 700, tracking=1.6, upper=True),
    "label_lg": Style(SANS, 14, 700, tracking=1.8, upper=True),
    "badge": Style(SANS, 12, 800, tracking=0.6, upper=True),
    "body": Style(SANS, 16, 480),
    "body_strong": Style(SANS, 16, 650),
    "body_lg": Style(SANS, 19, 560),
    "small": Style(SANS, 14, 500),
    "small_strong": Style(SANS, 14, 680),
    "num": Style(SANS, 16, 560, tabular=True),
    "num_strong": Style(SANS, 16, 720, tabular=True),
    "num_lg": Style(SANS, 22, 720, tabular=True),
    "num_xl": Style(SANS, 30, 700, tabular=True),
}


def style(name: str | Style) -> Style:
    if isinstance(name, Style):
        return name
    try:
        return STYLES[name]
    except KeyError:
        raise KeyError(f"unknown text style {name!r}; known: {', '.join(STYLES)}") from None


# Spacing scale
GAP = 16          # space between sibling layout cells (dividers sit in the middle)
PAD = 0           # inner padding of a cell
RULE = 1          # hairline weight
RULE_HEAVY = 3
