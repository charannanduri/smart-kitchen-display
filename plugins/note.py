"""Example plugin: a fridge note you can edit from your phone.

Point `url` at any plain-text file you can edit, e.g. a secret GitHub Gist's
"Raw" link, and whatever you write there shows up on the display. Or set `text`.

    modules:
      note:
        url: ${NOTE_URL}
        title: Note

Then place `{module: note}` anywhere in a page layout. This file is the whole
plugin: anything in plugins/*.py is loaded automatically.
"""
from __future__ import annotations

from kitchen import Box, Canvas, Module, SetupNeeded, fetch, register


@register("note")
class Note(Module):
    """A short note from a text URL (e.g. a secret Gist) or from config."""

    ttl = 300
    icon = "newspaper"
    private = True

    class Options(Module.Options):
        url: str = ""
        text: str = ""
        title: str = "Note"

    async def fetch(self, ctx):
        if self.options.url:
            return {"text": (await fetch.get_text(ctx.http, self.options.url)).strip()}
        if self.options.text:
            return {"text": self.options.text}
        raise SetupNeeded("Set a url or text for the note module.")

    def render(self, c: Canvas, box: Box, data, ctx) -> None:
        inner = self.header(c, box, self.options.title)
        y = inner.y + 12
        for para in data["text"].splitlines():
            for line in c.wrap(para, "callout", inner.w, max_lines=6) or [""]:
                if y > inner.b + 4:
                    return
                c.text(inner.x, y, line, "callout")
                y += 21
