from __future__ import annotations

import asyncio
import calendar as _cal
import html
import re
from datetime import datetime, timezone

import feedparser

from kitchen import Box, Canvas, Module, fetch, register
from kitchen.render.theme import BLACK, WHITE

_TAG = re.compile(r"<[^>]+>")
_WORD = re.compile(r"[A-Za-z][A-Za-z'’]{3,}")
STOP = {"with", "after", "from", "that", "this", "have", "will", "into", "over", "about", "what", "their",
        "they", "says", "said", "more", "than", "when", "were", "been", "amid", "could", "would", "your", "here",
        "live", "updates", "news", "just", "year", "years", "first"}
BREAKING_MARKERS = ("breaking", "live updates", "live:", "developing")


def _words(t: str) -> set[str]:
    return {w.lower().strip("'’") for w in _WORD.findall(t)} - STOP


def _clean(s: str) -> str:
    s = re.sub(r"\s+", " ", html.unescape(_TAG.sub(" ", s or ""))).strip()
    return re.sub(r"(?<=[a-z]),(?=[A-Z])", ", ", s)  # feeds sometimes drop the space: "Majors,Star"


class FeedSpec(Module.Options):
    name: str
    url: str


@register("news")
class News(Module):
    """Headlines from RSS feeds, clustered across sources so big stories rise; breaking-news detection."""

    ttl = 300

    class Options(Module.Options):
        feeds: list[FeedSpec]
        title: str = "Headlines"
        breaking_minutes: int = 90      # how recent a story must be to count as breaking
        ticker_items: int = 6
        ticker_seconds: int = 60

    async def fetch(self, ctx):
        async def one(f: FeedSpec):
            try:
                r = await fetch.get(ctx.http, f.url, retries=1)
            except Exception:  # noqa: BLE001 - one dead feed shouldn't empty the tile
                return []
            parsed = feedparser.parse(r.content)
            items = []
            for e in parsed.entries[:30]:
                t = e.get("published_parsed") or e.get("updated_parsed")
                ts = _cal.timegm(t) if t else None
                title = _clean(e.get("title", ""))
                source = f.name
                if " - " in title and "news.google" in f.url:  # Google News: "Headline - Publisher"
                    title, source = title.rsplit(" - ", 1)
                items.append({"title": title, "source": source, "ts": ts,
                              "summary": _clean(e.get("summary", ""))[:400]})
            return items

        lists = await asyncio.gather(*(one(f) for f in self.options.feeds))
        items = [i for lst in lists for i in lst if i["title"]]
        if not items:
            raise RuntimeError("no feed returned any items")
        now = datetime.now(timezone.utc).timestamp()
        # cluster near-duplicate stories across outlets
        clusters: list[dict] = []
        for it in sorted(items, key=lambda i: -(i["ts"] or 0)):
            w = _words(it["title"])
            for cl in clusters:
                inter = len(w & cl["words"])
                if inter >= 3 and inter / max(1, min(len(w), len(cl["words"]))) >= 0.5:
                    cl["sources"].add(it["source"])
                    cl["words"] |= w
                    break
            else:
                clusters.append({"lead": it, "words": w, "sources": {it["source"]}})
        out = []
        for cl in clusters:
            it = cl["lead"]
            age_min = (now - it["ts"]) / 60 if it["ts"] else 9999
            marked = any(m in it["title"].lower() for m in BREAKING_MARKERS)
            breaking = age_min <= self.options.breaking_minutes and (marked or len(cl["sources"]) >= 3)
            # importance: corroboration first, decayed by age
            score = len(cl["sources"]) * 3 + max(0.0, 6 - age_min / 60) + (10 if breaking else 0)
            out.append({**it, "sources": sorted(cl["sources"]), "breaking": breaking, "score": round(score, 2)})
        out.sort(key=lambda i: -i["score"])
        return {"items": out[:40]}

    # ------------------------------------------------------------------ render
    def render(self, c: Canvas, box: Box, data, ctx) -> None:
        v = ctx.slot.get("variant", "ticker")
        {"ticker": self._ticker, "briefing": self._briefing, "list": self._list}[v](c, box, data, ctx)

    def _when(self, it: dict, ctx) -> str:
        if not it.get("ts"):
            return ""
        d = datetime.fromtimestamp(it["ts"], ctx.tz)
        t = f"{d.hour % 12 or 12}:{d.minute:02d}{'a' if d.hour < 12 else 'p'}"
        return t if d.date() == ctx.now.date() else d.strftime("%a ") + t

    def _ticker(self, c: Canvas, box: Box, data, ctx) -> None:
        items = data["items"][: self.options.ticker_items]
        frames = []
        for it in items:
            f = Canvas(box.w, box.h)
            bl = box.h // 2 + c.cap_height("body_strong") // 2
            meta = f"{it['source']}  ·  {self._when(it, ctx)}".strip(" ·")
            if it["breaking"]:
                # Breaking news inverts the whole bar so it reads from across the room.
                f.rect(Box(0, 0, box.w, box.h), fill=BLACK)
                cap = f.cap_height("badge")
                b = Box(8, bl - cap - 4, f.measure("Breaking", "badge") + 12, cap + 9)
                f.rounded(b, 3, fill=WHITE)
                f.text(b.x + 6, bl, "Breaking", "badge", fill=BLACK)
                mw = f.text(box.w - 8, bl, meta, "small", anchor="rs", fill=WHITE)
                f.text(b.r + 12, bl, it["title"], "body_strong", max_width=box.w - b.r - mw - 30, fill=WHITE)
            else:
                b = f.badge(0, bl, "Latest", "badge", pad_x=6, pad_y=4)
                mw = f.text(box.w, bl, meta, "small", anchor="rs")
                f.text(b.r + 12, bl, it["title"], "body_strong", max_width=box.w - b.w - mw - 30)
            frames.append(f.to_1bit())
        if frames:
            c.image.paste(frames[0].convert("L"), (box.x, box.y))
            ctx.live.cycle(box, frames, every=self.options.ticker_seconds)

    def _briefing(self, c: Canvas, box: Box, data, ctx) -> None:
        items = data["items"]
        inner = self.header(c, box, self.options.title, ctx.now.strftime("%A %-I:%M %p") if False else None)
        if not items:
            return
        lead = items[0]
        y = inner.y + 4
        lines = c.wrap(lead["title"], "headline", inner.w, max_lines=3)
        asc = c.ascent("headline")
        for i, ln in enumerate(lines):
            c.text(inner.x, y + asc - 6 + i * 34, ln, "headline")
        y += asc - 6 + (len(lines) - 1) * 34 + 22
        meta = "  ·  ".join(lead["sources"][:3]) + "  ·  " + self._when(lead, ctx)
        if lead["breaking"]:
            b = c.badge(inner.x, y, "Breaking", "badge")
            c.text(b.r + 8, y, meta, "label")
        else:
            c.text(inner.x, y, meta, "label")
        y += 8
        if lead.get("summary"):
            for ln in c.wrap(lead["summary"], "italic_sm", inner.w, max_lines=2):
                y += 21
                c.text(inner.x, y, ln, "italic_sm")
        y += 14
        c.hline(inner.x, inner.r, y, 1)
        y += 6
        self._list_items(c, Box(inner.x, y, inner.w, inner.b - y), items[1:], ctx)

    def _list(self, c: Canvas, box: Box, data, ctx) -> None:
        inner = self.header(c, box, self.options.title)
        self._list_items(c, inner, data["items"], ctx)

    def _list_items(self, c: Canvas, box: Box, items: list[dict], ctx) -> None:
        y = box.y
        for it in items:
            lines = c.wrap(it["title"], "body_strong", box.w, max_lines=2)
            need = 19 * len(lines) + 20
            if y + need > box.b + 2:
                break
            for i, ln in enumerate(lines):
                c.text(box.x, y + 15 + i * 19, ln, "body_strong")
            meta_y = y + 15 + len(lines) * 19 - 1
            x = box.x
            if it["breaking"]:
                x = c.badge(x, meta_y, "Breaking", "badge", pad_y=2).r + 6
            c.text(x, meta_y, f"{it['source']}  ·  {self._when(it, ctx)}", "label")
            y += need + 4
