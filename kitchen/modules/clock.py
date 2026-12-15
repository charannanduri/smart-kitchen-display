from __future__ import annotations

from kitchen import Box, Canvas, Module, register
from kitchen.render.theme import clock_style

DATE_H = 30  # date line above the time, lock-screen style


@register("clock")
class Clock(Module):
    """The date and a large time, lock-screen style, drawn by the device so they're always current.

    The time sets itself as large as its slot allows (up to `max_size` px).
    """

    card = False

    class Options(Module.Options):
        show_date: bool = True
        date_format: str = "{dddd}, {mmmm} {d}"
        max_size: int = 150

    def _sample(self, ctx) -> str:
        return "23:58" if ctx.app.display.clock_24h else "12:58"

    def _size(self, width: int, ctx, height: int | None = None) -> int:
        # The device lays glyphs out by their advances, so measure the same way.
        st = clock_style(100)
        adv = sum(st.pil.getlength(ch, features=st.features) for ch in self._sample(ctx))
        size = max(40, min(self.options.max_size, int(width * 100 / adv) - 1))
        if height is not None:  # also fit the height we were given
            avail = height - (DATE_H if self.options.show_date else 0) - 4
            while size > 40 and self._digit_h(size) > avail:
                size -= 2
        return size

    @staticmethod
    def _digit_h(size: int) -> int:
        st = clock_style(size)
        return -st.pil.getbbox("0", anchor="ls")[1]

    def measure(self, c: Canvas, width: int, data, ctx):
        extra = (DATE_H if self.options.show_date else 0) + 4
        size = self._size(width, ctx)
        return (extra + self._digit_h(int(size * 0.8)), extra + self._digit_h(size))

    def render(self, c: Canvas, box: Box, data, ctx) -> None:
        y = box.y
        if self.options.show_date:
            cap = c.cap_height("title3")
            ctx.live.text(Box(box.x, y, box.w, DATE_H - 4), y + cap + 3, "title3", self.options.date_format,
                          font="date")
            y += DATE_H
        size = self._size(box.w, ctx, box.h)
        digit_h = self._digit_h(size)
        tpl = "{HH}:{mm}" if ctx.app.display.clock_24h else "{h}:{mm}"
        ctx.live.text(Box(box.x, y, box.w, digit_h + 4), y + digit_h, clock_style(size), tpl,
                      font=f"clock{size}")
