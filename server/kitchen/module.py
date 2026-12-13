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
            c.text(box.x, box.y + 30, data["greeting"], "title")

Drop it in plugins/ (or kitchen/modules/), add it to config.yaml, done.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, tzinfo
from typing import TYPE_CHECKING, Any, ClassVar

import httpx
from pydantic import BaseModel, ConfigDict

from .render.canvas import Box, Canvas

if TYPE_CHECKING:
    from .config import AppConfig
    from .live import LiveLayer


class SetupNeeded(Exception):
    """Raise from fetch() when the module is missing configuration (e.g. an API key).

    The tile then shows the message as a friendly setup hint instead of an error.
    """


@dataclass
class FetchContext:
    http: httpx.AsyncClient
    now: datetime
    tz: tzinfo
    app: "AppConfig"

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
    fetched_at: datetime | None = None


class Module:
    """Base class. Subclasses set `type_name` via @register and override fetch/render."""

    type_name: ClassVar[str] = ""
    #: how long fetched data stays fresh; a failed fetch falls back to cached data up to `max_stale`
    ttl: ClassVar[int] = 600
    max_stale: ClassVar[int] = 6 * 3600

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

    # ------------------------------------------------------------ helpers
    def render_message(self, c: Canvas, box: Box, title: str, message: str) -> None:
        """Default look for empty/error/setup states: quiet, never alarming."""
        c.text(box.x, box.y + c.cap_height("label"), title, "label")
        lines = c.wrap(message, "italic_sm", box.w, max_lines=max(1, (box.h - 24) // 22))
        y = box.y + 24 + c.ascent("italic_sm") - 4
        for ln in lines:
            c.text(box.x, y, ln, "italic_sm")
            y += 22

    def header(self, c: Canvas, box: Box, title: str, right: str | None = None) -> Box:
        """Section label in tracked small caps, with an optional right-aligned note.

        Returns the box remaining below the header.
        """
        cap = c.cap_height("label")
        c.text(box.x, box.y + cap, title, "label")
        if right:
            c.text(box.r, box.y + cap, right, "label", anchor="rs")
        return Box(box.x, box.y + cap + 10, box.w, box.h - cap - 10)
