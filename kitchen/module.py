"""The module contract. Every tile on the dashboard is a Module.

A module does two things, kept deliberately separate:

  fetch(ctx)                      -> data     network I/O; may fail; result is cached
  render(c, box, data, ctx)       -> None     pure drawing into its box; never does I/O

Writing a new one is a single file:

    from kitchen import Module, register

    @register("hello")
    class Hello(Module):
        class Options(Module.Options):
            name: str = "world"

        async def fetch(self, ctx):
            return {"greeting": f"Hello, {self.options.name}"}

        def render(self, c, box, data, ctx):
            c.text(box.x, box.y + 24, data["greeting"], "title2")

Drop it in plugins/ (or kitchen/modules/), add it to config.yaml, done.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, tzinfo
from typing import TYPE_CHECKING, Any, ClassVar

import httpx
from pydantic import BaseModel, ConfigDict

from .render.canvas import Box, Canvas
from .render.theme import HEADER_H

if TYPE_CHECKING:
    from .config import AppConfig
    from .live import LiveLayer


class SetupNeeded(Exception):
    """Raise from fetch() when the module is missing configuration (e.g. an API key).

    The tile then shows the message as a friendly setup hint instead of an error.
    With quiet=True (optional extras like Strava) the tile stays hidden instead,
    and the hint only appears in the build log and status.json.
    """

    def __init__(self, message: str, *, quiet: bool = False):
        super().__init__(message)
        self.quiet = quiet


@dataclass
class FetchContext:
    http: httpx.AsyncClient
    now: datetime
    tz: tzinfo
    app: "AppConfig"
    #: small per-module state kept between builds (encrypted), e.g. a rotating OAuth token
    memo: dict[str, Any] = field(default_factory=dict)

    @property
    def location(self):
        return self.app.location


@dataclass
class RenderContext:
    now: datetime
    tz: tzinfo
    app: "AppConfig"
    live: "LiveLayer"
    page: str
    slot: dict[str, Any] = field(default_factory=dict)  # per-slot options from the layout (e.g. variant)
    stale: bool = False                                  # data is a cached fallback
    peers: dict[str, Any] = field(default_factory=dict)  # other modules' data by id (see Module.uses)
    public: bool = False                                 # drawing the public web page: no personal details


class Module:
    """Base class. Subclasses set `type_name` via @register and override fetch/render.

    Optional, for an adaptive layout:
      visible(data, ctx)          -> False hides the tile; neighbours take its space
      measure(c, width, data, ctx) -> preferred content height, or (min, preferred)
    """

    type_name: ClassVar[str] = ""
    #: how long fetched data stays fresh; a failed fetch falls back to cached data up to `max_stale`
    ttl: ClassVar[int] = 600
    max_stale: ClassVar[int] = 6 * 3600
    #: fetch at most this often (seconds); between times the last result is reused. For rate-limited APIs.
    min_interval: ClassVar[int] = 0
    #: drawn on a rounded card (the layout adds the card and its padding)
    card: ClassVar[bool] = True
    #: symbol shown in the card header (see render.icons.SYMBOLS)
    icon: ClassVar[str | None] = None
    #: shows personal data (calendar, whereabouts...): left out of the public web page
    private: ClassVar[bool] = False

    class Options(BaseModel):
        model_config = ConfigDict(extra="forbid")

    def __init__(self, id: str, options: "Module.Options", app: "AppConfig"):
        self.id = id
        self.options = options
        self.app = app

    async def fetch(self, ctx: FetchContext) -> Any:  # pragma: no cover - default: no data
        return None

    def render(self, c: Canvas, box: Box, data: Any, ctx: RenderContext) -> None:
        raise NotImplementedError

    def uses(self) -> list[str]:
        """Ids of other modules whose data this one reads (via ctx.peers); they're fetched too."""
        return []

    def has_card(self, slot: dict[str, Any]) -> bool:
        """Whether this slot is drawn on a card; override to vary by variant."""
        return self.card

    def visible(self, data: Any, ctx: RenderContext) -> bool:
        """Is there anything worth showing right now? Hidden tiles give their space away."""
        return True

    def urgent(self, data: Any, ctx: RenderContext) -> bool:
        """Does this need to be seen right now? An urgent tile keeps its place when tiles
        take turns (layout `rotate`) or space is short."""
        return False

    def measure(self, c: Canvas, width: int, data: Any, ctx: RenderContext) -> int | tuple[int, int] | None:
        """Content height this tile would like at `width` (without card padding).

        Return an int, a (minimum, preferred) pair, or None to take whatever the
        layout gives. Only used for slots sized `height: auto`.
        """
        return None

    # ------------------------------------------------------------ helpers
    def header(self, c: Canvas, box: Box, title: str, right: str | None = None, icon: str | None = None) -> Box:
        """Card header: a symbol and a semibold title, with an optional note on the right.

        Returns the box remaining below the header.
        """
        from .render import icons  # local import: icons imports canvas

        icon = icon if icon is not None else self.icon
        bl = box.y + 15
        x = box.x
        if icon:
            icons.symbol(c, Box(x, box.y + 1, 18, 18), icon)
            x += 25
        tw = c.text(x, bl, title, "headline")
        if right:
            c.text(box.r, bl, right, "subhead", anchor="rs", max_width=max(0, box.r - x - tw - 12))
        return Box(box.x, box.y + HEADER_H, box.w, max(0, box.h - HEADER_H))

    def message_height(self, c: Canvas, width: int, message: str) -> int:
        return HEADER_H + 20 * len(c.wrap(message, "callout", width, max_lines=3)) - 4

    def render_message(self, c: Canvas, box: Box, title: str, message: str) -> None:
        """Setup hints and similar notes: quiet, never alarming."""
        inner = self.header(c, box, title)
        y = inner.y + 12
        for ln in c.wrap(message, "callout", box.w, max_lines=max(1, (inner.h + 6) // 20)):
            c.text(box.x, y, ln, "callout")
            y += 20


def hm(d: datetime, *, ampm: bool = True, space: bool = True) -> str:
    """'6:30 PM' (or '6:30' with ampm=False). Minutes are dropped on the hour when ampm and short."""
    t = f"{d.hour % 12 or 12}:{d.minute:02d}"
    if not ampm:
        return t
    return f"{t}{' ' if space else ''}{'AM' if d.hour < 12 else 'PM'}"


def miles(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Great-circle distance between two (lat, lon) points."""
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 3958.8 * 2 * math.asin(math.sqrt(h))


def hour_label(d: datetime) -> str:
    """'3 PM', as Apple Weather labels hours."""
    return f"{d.hour % 12 or 12} {'AM' if d.hour < 12 else 'PM'}"


def when(t: datetime, now: datetime) -> str:
    """When something will happen, from `now`: 'around 3 PM', 'tonight around 11 PM',
    'overnight around 2 AM', 'tomorrow around 7 AM', 'Wednesday around 2 PM'."""
    days, at = (t.date() - now.date()).days, f"around {hour_label(t)}".replace("12 AM", "midnight")
    if (t.replace(tzinfo=None) - now.replace(tzinfo=None)).total_seconds() <= 3 * 3600:
        return at
    if days == 0:
        return f"tonight {at}" if t.hour >= 18 and now.hour < 17 else at
    if days == 1:
        return f"overnight {at}" if t.hour < 5 else f"tomorrow {at}"
    return f"{t.strftime('%A')} {at}"
