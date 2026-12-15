"""Typography, spacing and surfaces for a 1-bit e-paper canvas.

The look follows Apple's Home app: one sans-serif family in a strict type ramp,
content grouped on rounded cards, and generous, consistent spacing. Modules ask
for a *named style* ("headline", "body", "footnote"...) instead of picking fonts
and sizes, so the whole dashboard is restyled from this one file.

The typeface is Inter, the open-source face closest to Apple's San Francisco.
Like SF, it has optical sizes, picked automatically: a "Display" cut (tighter,
finer) at 32 px and up, a sturdier "Text" cut for small sizes.
San Francisco itself isn't used because its license only covers mock-ups of
Apple-platform software and forbids redistribution (this repository is public).
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from PIL import ImageFont, features

FONT_DIR = Path(__file__).resolve().parent.parent / "assets" / "fonts"

SANS = "Inter[opsz,wght].ttf"  # variable: opsz 14..32, wght 100..900

HAS_RAQM = features.check("raqm")
LAYOUT = ImageFont.Layout.RAQM if HAS_RAQM else ImageFont.Layout.BASIC

BLACK = 0
WHITE = 255


@dataclass(frozen=True)
class Style:
    font: str
    size: int
    weight: int = 400            # variable-font weight axis
    tracking: float = 0.0        # extra px between letters (disables kerning; use sparingly)
    upper: bool = False
    tabular: bool = False        # tabular figures, so columns of numbers line up
    feat: tuple[str, ...] = ()   # extra OpenType features, e.g. ("case",) centres colons on digits

    @property
    def pil(self) -> ImageFont.FreeTypeFont:
        return _load(self.font, self.size, self.weight)

    @property
    def features(self) -> list[str] | None:
        if not HAS_RAQM:
            return None
        f = (["tnum"] if self.tabular else []) + list(self.feat)
        return f or None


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


def sans(size: int, weight: int = 400, **kw) -> Style:
    return Style(SANS, size, weight, **kw)


# ---------------------------------------------------------------------------
# The type ramp, after Apple's text styles, scaled for a 7.5" 800x480 panel
# read from across a kitchen. Nothing is smaller than 15 px (MIN_SIZE): smaller
# text can't be read from across the room. Weights are a touch heavier than on a
# phone so strokes survive 1-bit rendering.
# ---------------------------------------------------------------------------
MIN_SIZE = 15

STYLES: dict[str, Style] = {
    "large_title": sans(34, 700),
    "title1": sans(28, 700),
    "title2": sans(22, 700),
    "title3": sans(20, 620),
    "headline": sans(18, 650),
    "body": sans(18, 460),
    "callout": sans(17, 460),
    "callout_strong": sans(17, 640),
    "subhead": sans(16, 470),
    "subhead_strong": sans(16, 640),
    "footnote": sans(15, 500),
    "footnote_strong": sans(15, 660),
    "caption": sans(15, 680),
    # numbers
    "temp_hero": sans(68, 330),
    "temp_lg": sans(40, 380),
    "value": sans(22, 650, tabular=True),
    "value_sm": sans(18, 640, tabular=True),
    "num": sans(16, 500, tabular=True),
    "num_strong": sans(16, 660, tabular=True),
}
assert all(s.size >= MIN_SIZE for s in STYLES.values())


def clock_style(size: int) -> Style:
    """The big clock: Display cut, semibold, with the colon centred on the digits."""
    return sans(size, 600, feat=("case",))


def style(name: str | Style) -> Style:
    if isinstance(name, Style):
        return name
    try:
        return STYLES[name]
    except KeyError:
        raise KeyError(f"unknown text style {name!r}; known: {', '.join(STYLES)}") from None


# ---------------------------------------------------------------------------
# Spacing and surfaces
# ---------------------------------------------------------------------------
GAP = 12           # between cards
CARD_RADIUS = 16
CARD_STROKE = 2
CARD_PAD_X = 14
CARD_PAD_Y = 11
HEADER_H = 30      # card header row (icon + title), including the space below it
