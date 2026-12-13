from __future__ import annotations

from kitchen import Box, Canvas, Module, register
from kitchen.render.theme import style


@register("clock")
class Clock(Module):
    """The time and date, drawn by the device itself so they're always current."""

    class Options(Module.Options):
        show_date: bool = True
        date_format: str = "{dddd}, {mmmm} {d}"

    def render(self, c: Canvas, box: Box, data, ctx) -> None:
        time_tpl = "{HH}:{mm}" if ctx.app.display.clock_24h else "{h}:{mm}"
        st = style("clock")
        digit_h = -st.pil.getbbox("0", anchor="ls")[1]
        top_pad = 2
        baseline = box.y + top_pad + digit_h
        ctx.live.text(Box(box.x, box.y, box.w, digit_h + top_pad + 6), baseline, "clock", time_tpl)
        if self.options.show_date:
            dst = style("date")
            bl = baseline + 14 + c.ascent(dst) - 6
            ctx.live.text(Box(box.x, bl - c.ascent(dst), box.w, c.ascent(dst) + 8), bl, "date",
                          self.options.date_format)
