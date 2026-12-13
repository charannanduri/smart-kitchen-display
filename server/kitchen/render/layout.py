"""Tiling layout: a page is a tree of rows/columns whose leaves are module slots.

    layout:
      rows:
        - columns:
            - width: 292
              rows:
                - {module: clock, height: 150}
                - {module: weather}
            - {module: calendar}
        - {module: ticker, height: 36}

Sizes are pixels or "<n>fr" (a share of the space left over; default 1fr).
Siblings are separated by theme.GAP, with a hairline divider drawn in the gap
unless the node says `divider: false`.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .canvas import Box, Canvas
from .theme import GAP


@dataclass
class Slot:
    module: str
    box: Box
    options: dict[str, Any] = field(default_factory=dict)


@dataclass
class Divider:
    x1: int
    y1: int
    x2: int
    y2: int
    style: str = "hair"  # hair | heavy | dotted


def _size(spec: Any) -> tuple[int, float]:
    """Return (fixed_px, fr). Exactly one is non-zero."""
    if spec is None:
        return 0, 1.0
    if isinstance(spec, (int, float)):
        return int(spec), 0.0
    s = str(spec).strip()
    if s.endswith("fr"):
        return 0, float(s[:-2] or 1)
    if s.endswith("px"):
        s = s[:-2]
    return int(s), 0.0


def _split(total: int, specs: list[Any], gap: int) -> list[int]:
    fixed = [_size(s) for s in specs]
    avail = total - gap * (len(specs) - 1) - sum(f for f, _ in fixed)
    frs = sum(fr for _, fr in fixed)
    out, acc = [], 0.0
    for f, fr in fixed:
        if fr:
            share = avail * fr / frs if frs else 0
            out.append(int(round(acc + share) - round(acc)))
            acc += share
        else:
            out.append(f)
    return out


def solve(node: dict, box: Box, slots: list[Slot] | None = None, dividers: list[Divider] | None = None,
          gap: int = GAP) -> tuple[list[Slot], list[Divider]]:
    slots = [] if slots is None else slots
    dividers = [] if dividers is None else dividers
    if "module" in node:
        opts = {k: v for k, v in node.items() if k not in ("module", "width", "height", "divider")}
        slots.append(Slot(node["module"], box, opts))
        return slots, dividers
    if "rows" in node:
        kids = node["rows"]
        sizes = _split(box.h, [k.get("height") for k in kids], gap)
        y = box.y
        for i, (kid, h) in enumerate(zip(kids, sizes)):
            solve(kid, Box(box.x, y, box.w, h), slots, dividers, gap)
            y += h
            if i < len(kids) - 1:
                if kids[i + 1].get("divider", True) and kid.get("divider", True):
                    dividers.append(Divider(box.x, y + gap // 2, box.r, y + gap // 2, kids[i + 1].get("rule", "hair")))
                y += gap
        return slots, dividers
    if "columns" in node:
        kids = node["columns"]
        sizes = _split(box.w, [k.get("width") for k in kids], gap)
        x = box.x
        for i, (kid, w) in enumerate(zip(kids, sizes)):
            solve(kid, Box(x, box.y, w, box.h), slots, dividers, gap)
            x += w
            if i < len(kids) - 1:
                if kids[i + 1].get("divider", True) and kid.get("divider", True):
                    dividers.append(Divider(x + gap // 2, box.y, x + gap // 2, box.b, kids[i + 1].get("rule", "hair")))
                x += gap
        return slots, dividers
    raise ValueError(f"layout node needs one of module/rows/columns: {node!r}")


def draw_dividers(c: Canvas, dividers: list[Divider]) -> None:
    for d in dividers:
        if d.x1 == d.x2:
            if d.style == "dotted":
                for y in range(d.y1, d.y2, 3):
                    c.draw.point((d.x1, y), fill=0)
            else:
                c.vline(d.x1, d.y1, d.y2, 3 if d.style == "heavy" else 1)
        else:
            if d.style == "dotted":
                c.dotted_hline(d.x1, d.x2, d.y1)
            else:
                c.hline(d.x1, d.x2, d.y1 - (1 if d.style == "heavy" else 0), 3 if d.style == "heavy" else 1)
