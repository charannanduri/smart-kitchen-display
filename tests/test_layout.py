"""Layout solver rules: tiles taking turns, urgent tiles keeping their place, `most`,
and extras that only fill room to spare.  python tests/test_layout.py"""
from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from kitchen.render.canvas import Box  # noqa: E402
from kitchen.render.layout import Solver  # noqa: E402


class Fake:
    """Every tile wants `heights[module]` px; `urgent` names the ones that are."""

    def __init__(self, heights: dict[str, int], shown: set[str] | None = None, urgent: set[str] = frozenset()):
        self.heights, self.shown, self.urgent_ = heights, shown or set(heights), urgent

    def visible(self, node):
        return node["module"] in self.shown

    def measure(self, node, width):
        h = self.heights[node["module"]]
        return h, h

    def urgent(self, node):
        return node["module"] in self.urgent_


def column(rotate=10, most=None, extra=False):
    node = {"rotate": rotate, "rows": [
        {"module": "trains", "height": "auto", "priority": 3},
        {"module": "calendar", "height": "auto", "priority": 1},
        {"module": "sports", "height": "auto", "priority": 0},
    ]}
    if most:
        node["most"] = most
    if extra:
        node["rows"].append({"module": "chart", "height": "auto", "priority": -3, "extra": True})
    return node


T0 = datetime(2026, 12, 14, 10, 0, tzinfo=timezone.utc)
BOX = Box(0, 0, 372, 300)


def shown(resolver, node, at=T0, box=BOX):
    return [s.module for s in Solver(resolver, at).solve(node, box)]


def main() -> None:
    tall = {"trains": 140, "calendar": 140, "sports": 140, "chart": 100}

    # Only two of three fit: over a 30-minute cycle each one gets a turn, in the configured order.
    seen = [shown(Fake(tall), column(), T0 + timedelta(minutes=10 * k)) for k in range(6)]
    assert all(len(s) == 2 for s in seen), seen
    for m in ("trains", "calendar", "sports"):
        assert any(m in s for s in seen), (m, seen)
    for s in seen:
        assert s == sorted(s, key=["trains", "calendar", "sports"].index), s  # order never changes
    assert seen[:3] == seen[3:], seen  # the same cycle again

    # Without `rotate` the least important tile never shows.
    node = column(rotate=None)
    del node["rotate"]
    assert all("sports" not in shown(Fake(tall), node, T0 + timedelta(minutes=10 * k)) for k in range(6))

    # An urgent tile (a game on) keeps its place whatever the turn.
    live = [shown(Fake(tall, urgent={"sports"}), column(), T0 + timedelta(minutes=10 * k)) for k in range(6)]
    assert all("sports" in s for s in live), live

    # Everything fits: no rotation, all three.
    short = {"trains": 80, "calendar": 80, "sports": 80, "chart": 100}
    assert shown(Fake(short), column()) == ["trains", "calendar", "sports"]

    # `most: 2` caps the tiles even with room, and they still take turns.
    capped = [shown(Fake(short), column(most=2), T0 + timedelta(minutes=10 * k)) for k in range(3)]
    assert all(len(s) == 2 for s in capped) and len({tuple(s) for s in capped}) > 1, capped

    # An extra fills room to spare and never pushes a tile out...
    one = {"trains": 80, "calendar": 80, "sports": 80, "chart": 100}
    assert shown(Fake(one, shown={"trains", "chart"}), column(extra=True)) == ["trains", "chart"]
    assert "chart" not in shown(Fake(tall), column(extra=True))
    # ...and doesn't keep the column on the page by itself.
    assert shown(Fake(one, shown={"chart"}), column(extra=True)) == []

    print("test_layout: ok")


if __name__ == "__main__":
    main()
