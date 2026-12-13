"""Small reusable pieces built from canvas + icons."""
from __future__ import annotations

from typing import TYPE_CHECKING

from . import icons
from .canvas import Box, Canvas
from .theme import BLACK, WHITE

if TYPE_CHECKING:
    from ..live import LiveLayer

CHIP_H = 30
CHIP_STYLE = "subhead_strong"


def chip_width(c: Canvas, text: str, icon: str | None = None) -> int:
    return 11 + (22 if icon else 0) + c.measure(text, CHIP_STYLE) + 12


def chip(c: Canvas, x: int, y: int, text: str, icon: str | None = None, *, invert: bool = False,
         live: "LiveLayer | None" = None, sample: str | None = None) -> Box:
    """A status capsule, like the summary chips at the top of Apple's Home app.

    With `live`, `text` is a template the device fills in (e.g. "{in_temp}") and
    `sample` is the widest text it can take, which sets the chip's width.
    """
    w = chip_width(c, sample or text, icon)
    box = Box(x, y, w, CHIP_H)
    ink, paper = (WHITE, BLACK) if invert else (BLACK, WHITE)
    c.capsule(box, fill=paper, outline=None if invert else BLACK, width=2)
    tx = x + 11
    if icon:
        icons.symbol(c, Box(tx, y + (CHIP_H - 16) // 2, 16, 16), icon, fill=ink)
        tx += 22
    bl = y + CHIP_H // 2 + c.cap_height(CHIP_STYLE) // 2
    if live is not None:
        live.text(Box(tx, y + 5, box.r - 10 - tx, CHIP_H - 10), bl, CHIP_STYLE, text)
    else:
        c.text(tx, bl, text, CHIP_STYLE, fill=ink)
    return box
