"""An AI agent's to-do list on the kitchen screen (e.g. Meta's Muse).

The agent keeps a small status file up to date, for Muse through its GitHub
connector in a *private* repository, and this tile shows what needs you and what
it's working on. Nothing current, no tile.

The file is JSON:

    {"updated": "2026-12-14T08:05:00-06:00",
     "items": [
       {"text": "Approve the Friday 7:30 dinner reservation", "status": "needs_you"},
       {"text": "Comparing flights to Cleveland for the 23rd", "status": "working"},
       {"text": "Ordered paper towels, arriving Tuesday", "status": "done",
        "at": "2026-12-14T07:50:00-06:00"},
       {"text": "Recycling goes out tonight", "status": "info", "until": "2026-12-14T22:00:00-06:00"}]}

or a Markdown list: "- [!] needs you", "- [ ] working on it", "- [x] done", "- note".
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timedelta, timezone

from kitchen import Box, Canvas, Module, SetupNeeded, fetch, register
from kitchen.module import hm
from kitchen.render import icons
from kitchen.render.theme import HEADER_H

STATUS = {"needs_you": "needs_you", "needs-you": "needs_you", "needs you": "needs_you", "action": "needs_you",
          "approval": "needs_you", "waiting": "needs_you", "!": "needs_you",
          "working": "working", "in_progress": "working", "in progress": "working", "doing": "working", " ": "working",
          "done": "done", "completed": "done", "complete": "done", "x": "done",
          "info": "info", "fyi": "info", "note": "info", "reminder": "info"}
ORDER = {"needs_you": 0, "working": 1, "info": 2, "done": 3}
LINE = 20
_MD = re.compile(r"^\s*[-*•]\s*(?:\[(.)\]\s*)?(?:(needs you|working|done|fyi|note)\s*[:\-–]\s*)?(.+?)\s*$", re.I)


def _when(v) -> datetime | None:
    if not v:
        return None
    try:
        d = datetime.fromisoformat(str(v))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def parse(text: str) -> dict:
    """Normalise the agent's file (JSON or a Markdown list) to {updated, items: [{text, status, at, until}]}."""
    try:
        j = json.loads(text)
    except ValueError:
        j = None
    raw: list = []
    updated = None
    if isinstance(j, dict):
        raw, updated = j.get("items") or [], j.get("updated")
    elif isinstance(j, list):
        raw = j
    else:
        for line in text.splitlines():
            m = _MD.match(line)
            if m:
                raw.append({"text": m[3], "status": (m[2] or m[1] or "info").lower()})
    items = []
    for it in raw:
        if isinstance(it, str):
            it = {"text": it}
        if not isinstance(it, dict) or not str(it.get("text") or it.get("title") or "").strip():
            continue
        items.append({"text": str(it.get("text") or it.get("title")).strip(),
                      "status": STATUS.get(str(it.get("status") or "info").lower(), "info"),
                      "at": it.get("at"), "until": it.get("until")})
    return {"updated": updated, "items": items}


@register("agent")
class Agent(Module):
    """What your AI agent (e.g. Muse) needs from you and is working on, from a status file it keeps."""

    icon = "sparkles"
    ttl = 300
    private = True

    class Options(Module.Options):
        url: str = ""                  # the status file: a GitHub contents API URL, or any https URL
        token: str = ""                # a read-only token, for a file in a private repository
        title: str = "Muse"
        max_age_hours: int = 36        # a file the agent hasn't touched in this long is ignored
        done_hours: int = 12           # finished items stay this long
        max_items: int = 4

    async def fetch(self, ctx):
        o = self.options
        if not o.url:
            if os.environ.get("KITCHEN_DEMO"):
                return self.demo(ctx)
            raise SetupNeeded("Set MUSE_FEED_URL (and MUSE_FEED_TOKEN) to show what Muse is doing.", quiet=True)
        headers = {}
        if "api.github.com" in o.url:
            headers["Accept"] = "application/vnd.github.raw+json"
        if o.token:
            headers["Authorization"] = f"Bearer {o.token}"
        return parse(await fetch.get_text(ctx.http, o.url, headers=headers))

    def demo(self, ctx):
        now = ctx.now
        return {"updated": (now - timedelta(minutes=25)).isoformat(), "items": [
            {"text": "Approve the Friday 7:30 PM table for four", "status": "needs_you", "at": None, "until": None},
            {"text": "Comparing flights to Cleveland for the 23rd", "status": "working", "at": None, "until": None},
            {"text": "Ordered paper towels, arriving Tuesday", "status": "done",
             "at": (now - timedelta(hours=2)).isoformat(), "until": None},
        ]}

    # ------------------------------------------------------------------ what's current
    def _items(self, data, ctx) -> list[dict]:
        if not data:
            return []
        now = ctx.now
        updated = _when(data.get("updated"))
        fresh = updated is None or now - updated <= timedelta(hours=self.options.max_age_hours)
        out = []
        for it in data.get("items") or []:
            until, at = _when(it.get("until")), _when(it.get("at")) or updated
            if until is not None:
                if until < now:
                    continue
            elif not fresh:
                continue
            if it["status"] == "done" and at is not None and now - at > timedelta(hours=self.options.done_hours):
                continue
            out.append(it)
        out.sort(key=lambda i: ORDER[i["status"]])
        return out[: self.options.max_items]

    def visible(self, data, ctx) -> bool:
        return any(i["status"] != "done" for i in self._items(data, ctx))

    def urgent(self, data, ctx) -> bool:
        return any(i["status"] == "needs_you" for i in self._items(data, ctx))

    def _rows(self, c: Canvas, width: int, items: list[dict]) -> list[tuple[dict, list[str], int]]:
        rows = []
        for it in items:
            if it["status"] == "needs_you":
                lead = c.measure("Needs you", "caption") + 14 + 8
                rows.append((it, c.wrap(it["text"], "callout_strong", width - lead, max_lines=2), lead))
            else:
                rows.append((it, c.wrap(it["text"], "callout", width - 24, max_lines=2), 24))
        return rows

    def measure(self, c: Canvas, width: int, data, ctx):
        rows = self._rows(c, width, self._items(data, ctx))
        if not rows:
            return None
        heights = [LINE * len(lines) + 6 for _, lines, _ in rows]
        return (HEADER_H + heights[0] + 2, HEADER_H + sum(heights) + 2)

    def render(self, c: Canvas, box: Box, data, ctx) -> None:
        items = self._items(data, ctx)
        need = sum(i["status"] == "needs_you" for i in items)
        updated = _when((data or {}).get("updated"))
        right = f"{need} {'needs' if need == 1 else 'need'} you" if need else (
            f"Updated {hm(updated.astimezone(ctx.tz))}" if updated else None)
        inner = self.header(c, box, self.options.title, right)
        y = inner.y - 2
        for it, lines, lead in self._rows(c, inner.w, items):
            h = LINE * len(lines) + 6
            if y + h > inner.b + 6:
                break
            bl = y + 14
            if it["status"] == "needs_you":
                c.badge(inner.x, bl - 1, "Needs you", "caption", pad_x=7, pad_y=3)
                for k, ln in enumerate(lines):
                    c.text(inner.x + lead, bl + k * LINE, ln, "callout_strong")
            else:
                sym = {"working": "ellipsis", "done": "check", "info": "bell"}[it["status"]]
                icons.symbol(c, Box(inner.x, bl - 13, 16, 16), sym)
                for k, ln in enumerate(lines):
                    c.text(inner.x + lead, bl + k * LINE, ln, "callout")
            y += h
