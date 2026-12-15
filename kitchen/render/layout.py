"""Adaptive layout: a page is a tree of rows and columns whose leaves are module slots.

    layout:
      rows:
        - columns:
            - rows:
                - {module: clock, height: auto}
                - {module: weather, variant: week}
            - width: 384
              rows:
                - {module: calendar, height: auto, grow: 1}
                - {module: trains, height: auto}
        - {module: headlines, variant: ticker, height: 40}

Sizes (width in columns, height in rows):
  240        fixed pixels
  2fr        a share of the space left over (the default is 1fr)
  auto       as much as the module asks for (Module.measure), shrinking down to
             its minimum when space is short

The layout adapts to what there is to show:
  * A slot whose module has nothing to show (Module.visible() is False, e.g. no
    events today) is removed, and its siblings take over the space. A row or
    column left with no visible children disappears too.
  * `when: {hours: "06:00-09:30", days: "mon-fri"}` shows a node only then.
  * When space is short, `auto` children shrink toward their minimum, those
    with the lowest `priority` first (default 0; ties: the last child first).
    If even the minimums don't fit, children that have a `priority` are left out
    in that same order, so a busy moment shows the most important tiles rather
    than squashed ones. Children without one are never left out.
  * Space nobody claims goes to children marked `grow: <weight>`; if none is
    visible, the last child stretches, so cards always line up at the edges.
  * `wrap_below: 600` on a columns node stacks its children as rows when the
    node is narrower than that (like CSS flex-wrap), so a tile can move from
    side-by-side to stacked when a neighbouring column disappears.
  * `most: 3` on a rows node shows at most that many children with a priority.
  * `rotate: 10` on a rows node: when its children with a priority of 0 or more
    don't all fit (or there are more than `most`), they take turns: every 10
    minutes the next one is sure of a place. A tile that is urgent right now
    (Module.urgent: a game on, an event within the hour) keeps its place whatever
    the turn. Negative priorities never take a turn: they show only when there's room.
  * `extra: true` marks a filler: it shows only alongside other visible children
    (and, with a negative priority, only when there's room), and doesn't keep its
    row or column on the page by itself.

Slots are drawn on a card (see Module.card) unless the node says `card: false`.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol

from .canvas import Box
from .theme import GAP

LAYOUT_KEYS = {"module", "rows", "columns", "width", "height", "grow", "priority", "when", "wrap_below",
               "card", "gap", "rotate", "most", "extra"}
DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


@dataclass
class Slot:
    module: str
    box: Box
    options: dict[str, Any] = field(default_factory=dict)
    node: dict[str, Any] = field(default_factory=dict)


class Resolver(Protocol):
    """What the solver needs to know about module slots (provided by build.py)."""

    def visible(self, node: dict) -> bool: ...

    def measure(self, node: dict, width: int) -> tuple[int, int] | None:
        """(minimum, preferred) outer height of a module slot at this width; None = no preference."""

    def urgent(self, node: dict) -> bool:
        """Does this module slot need to be seen right now (it then keeps its place)?"""


# ------------------------------------------------------------------ conditions
def _minutes(hhmm: str) -> int:
    h, m = hhmm.strip().split(":")
    return int(h) * 60 + int(m)


def _days(spec: str | list[str]) -> set[int]:
    items = spec if isinstance(spec, list) else [s for s in str(spec).replace(" ", "").split(",") if s]
    out: set[int] = set()
    for it in items:
        it = it.lower()[:7]
        if "-" in it:
            a, b = (DAYS.index(x[:3]) for x in it.split("-"))
            i = a
            while True:
                out.add(i)
                if i == b:
                    break
                i = (i + 1) % 7
        else:
            out.add(DAYS.index(it[:3]))
    return out


def when_ok(spec: dict | None, now: datetime) -> bool:
    if not spec:
        return True
    if "days" in spec and now.weekday() not in _days(spec["days"]):
        return False
    if "hours" in spec:
        a, b = (_minutes(x) for x in str(spec["hours"]).split("-"))
        t = now.hour * 60 + now.minute
        inside = a <= t < b if a <= b else (t >= a or t < b)  # windows may wrap midnight
        if not inside:
            return False
    return True


# ------------------------------------------------------------------ sizing
def _spec(v: Any) -> tuple[str, float]:
    """('px'|'fr'|'auto', value)."""
    if v is None:
        return "fr", 1.0
    if isinstance(v, (int, float)):
        return "px", float(v)
    s = str(v).strip()
    if s == "auto":
        return "auto", 0.0
    if s.endswith("fr"):
        return "fr", float(s[:-2] or 1)
    return "px", float(s.removesuffix("px"))


def _kids(node: dict) -> list[dict]:
    return node.get("rows") or node.get("columns") or []


class Solver:
    def __init__(self, resolver: Resolver, now: datetime, gap: int = GAP):
        self.r, self.now, self.gap = resolver, now, gap

    # visibility --------------------------------------------------------
    def visible(self, node: dict) -> bool:
        if not when_ok(node.get("when"), self.now):
            return False
        if "module" in node:
            return self.r.visible(node)
        return any(self.visible(k) for k in _kids(node) if not k.get("extra"))

    def _stacked(self, node: dict, width: int) -> bool:
        if "rows" in node:
            return True
        return "columns" in node and width < node.get("wrap_below", 0)

    # intrinsic heights ---------------------------------------------------
    def measure(self, node: dict, width: int) -> tuple[int, int]:
        """(min, preferred) height of any node at this width. Flexible nodes report (0, 0)."""
        if "module" in node:
            return self.r.measure(node, width) or (0, 0)
        kids = [k for k in _kids(node) if self.visible(k)]
        if not kids:
            return (0, 0)
        gap = node.get("gap", self.gap)
        if self._stacked(node, width):
            ms = []
            for k in kids:
                kind, v = _spec(k.get("height", "auto" if "columns" in node else None))
                ms.append((int(v), int(v)) if kind == "px" else self.measure(k, width))
            hi = gap * (len(kids) - 1) + sum(m[1] for m in ms)
            # Short of space it leaves out children that have a priority (see _fit): its minimum
            # is that of the ones it always keeps (if all have one, the one it keeps last).
            keep = [j for j, k in enumerate(kids) if "priority" not in k]
            if not keep:
                keep = [max(range(len(kids)), key=lambda j: (float(kids[j]["priority"]), -j))]
            return (gap * (len(keep) - 1) + sum(ms[j][0] for j in keep), hi)
        widths = self._alloc(width, kids, "width", gap, [None] * len(kids))
        ms = [self.measure(k, w) for k, w in zip(kids, widths)]
        return (max(m[0] for m in ms), max(m[1] for m in ms))

    def _intrinsic(self, node: dict, width: int) -> tuple[int, int] | None:
        """Like measure(), but None for a module with no size preference (it then flexes)."""
        if "module" in node:
            return self.r.measure(node, width)
        return self.measure(node, width)

    # allocation along one axis ----------------------------------------------
    def _alloc(self, total: int, kids: list[dict], key: str, gap: int,
               intrinsic: list[tuple[int, int] | None], stretch: bool = True) -> list[int]:
        n = len(kids)
        avail = total - gap * (n - 1)
        specs = [_spec(k.get(key)) for k in kids]
        sizes = [0.0] * n
        mins = [0.0] * n
        reserve = [0.0] * n  # flexible children still keep their minimum
        for i, (kind, v) in enumerate(specs):
            if kind == "px":
                sizes[i] = mins[i] = v
            elif kind == "auto" and intrinsic[i] is not None:
                mins[i], sizes[i] = intrinsic[i]
            elif intrinsic[i] is not None:
                reserve[i] = intrinsic[i][0]
        rest = avail - sum(sizes) - sum(reserve)
        if rest < 0:  # too much: shrink auto children down to their minimum, lowest priority first
            order = sorted(range(n), key=lambda i: (float(kids[i].get("priority", 0)), -i))
            for i in order:
                if specs[i][0] == "auto" and rest < 0:
                    cut = min(-rest, sizes[i] - mins[i])
                    sizes[i] -= cut
                    rest += cut
        if rest < 0 and sum(reserve) > 0:  # still too much: flexible children give back their minimum
            tot = sum(reserve)
            cut = min(-rest, tot)
            reserve = [r - cut * r / tot for r in reserve]
            rest += cut
        frs = [(i, v) for i, (kind, v) in enumerate(specs) if kind == "fr" or (kind == "auto" and intrinsic[i] is None)]
        for i in range(n):
            sizes[i] += reserve[i]
        if rest > 0:
            if frs:
                weights = [(i, v or 1.0) for i, v in frs]
            else:
                weights = [(i, float(k.get("grow", 0))) for i, k in enumerate(kids) if k.get("grow")]
                if not weights and stretch:
                    weights = [(n - 1, 1.0)]
            tot = sum(w for _, w in weights)
            acc = 0.0
            for i, w in weights:
                share = rest * w / tot
                sizes[i] += round(acc + share) - round(acc)
                acc += share
        return [max(0, int(round(s))) for s in sizes]

    def _turns(self, node: dict, kids: list[dict]) -> list[dict]:
        """Priorities for this moment: urgent children first, then (with `rotate`) the one
        whose turn it is, then the configured order."""
        takers = [i for i, k in enumerate(kids) if float(k.get("priority", -1)) >= 0]
        turn = None
        if node.get("rotate") and takers:
            step = int(self.now.timestamp() // (float(node["rotate"]) * 60))
            turn = takers[step % len(takers)]
        out = []
        for i, k in enumerate(kids):
            if "priority" in k:
                urgent = "module" in k and getattr(self.r, "urgent", lambda n: False)(k)
                k = {**k, "priority": float(k["priority"]) + (2000 if urgent else 1000 if i == turn else 0)}
            out.append(k)
        return out

    def _fit(self, kids: list[dict], intrinsic: list, total: int, key: str, gap: int,
             most: int | None = None) -> tuple[list, list]:
        """Leave out children that have a priority, lowest first (ties: last first), until the
        minimums fit (and at most `most` of them are left). Extras come only when every
        other child has its preferred size and there's still room."""
        def size(k: dict, m, which: int) -> float:
            kind, v = _spec(k.get(key))
            return v if kind == "px" else (m[which] if m else 0)

        extras = {j for j, k in enumerate(kids) if k.get("extra")}
        if extras:
            used = sum(size(kids[j], intrinsic[j], 1) + gap for j in range(len(kids)) if j not in extras) - gap
            for j in sorted(extras, key=lambda j: -float(kids[j].get("priority", 0))):
                if used + gap + size(kids[j], intrinsic[j], 0) <= total:
                    used += gap + size(kids[j], intrinsic[j], 0)
                    extras.discard(j)       # it fits: keep it
            kids = [k for j, k in enumerate(kids) if j not in extras]
            intrinsic = [m for j, m in enumerate(intrinsic) if j not in extras]
        kids, intrinsic = list(kids), list(intrinsic)
        while len(kids) > 1:
            need = gap * (len(kids) - 1) + sum(size(k, m, 0) for k, m in zip(kids, intrinsic))
            optional = [j for j, k in enumerate(kids) if "priority" in k]
            if need <= total and (most is None or len(optional) <= most):
                break
            if not optional:
                break
            i = min(optional, key=lambda j: (float(kids[j]["priority"]), -j))
            del kids[i], intrinsic[i]
        return kids, intrinsic

    # placement ------------------------------------------------------------------
    def solve(self, node: dict, box: Box) -> list[Slot]:
        slots: list[Slot] = []
        if self.visible(node):
            self._place(node, box, slots)
        return slots

    def _place(self, node: dict, box: Box, slots: list[Slot]) -> None:
        if "module" in node:
            opts = {k: v for k, v in node.items() if k not in LAYOUT_KEYS}
            slots.append(Slot(node["module"], box, opts, node))
            return
        if "rows" not in node and "columns" not in node:
            raise ValueError(f"layout node needs one of module/rows/columns: {node!r}")
        kids = [k for k in _kids(node) if self.visible(k)]
        if not kids:
            return
        gap = node.get("gap", self.gap)
        if self._stacked(node, box.w):
            key = "height"
            if "columns" in node:  # wrapped: children size to their content
                kids = [{**k, "height": k.get("height", "auto")} for k in kids]
            kids = self._turns(node, kids)
            intrinsic = [None if _spec(k.get(key))[0] == "px" else self._intrinsic(k, box.w) for k in kids]
            kids, intrinsic = self._fit(kids, intrinsic, box.h, key, gap, node.get("most"))
            sizes = self._alloc(box.h, kids, key, gap, intrinsic)
            y = box.y
            for k, h in zip(kids, sizes):
                if h > 0:
                    self._place(k, Box(box.x, y, box.w, h), slots)
                y += h + gap
        else:
            sizes = self._alloc(box.w, kids, "width", gap, [None] * len(kids))
            x = box.x
            for k, w in zip(kids, sizes):
                if w > 0:
                    self._place(k, Box(x, box.y, w, box.h), slots)
                x += w + gap


def used_modules(node: dict, out: set[str] | None = None) -> set[str]:
    out = set() if out is None else out
    if "module" in node:
        out.add(node["module"])
    for k in _kids(node):
        used_modules(k, out)
    return out
