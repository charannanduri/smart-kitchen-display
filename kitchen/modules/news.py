from __future__ import annotations

import asyncio
import html
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

from kitchen import Box, Canvas, Module, fetch, register
from kitchen.module import hm
from kitchen.render.theme import BLACK, WHITE

_TAG = re.compile(r"<[^>]+>")
_WORD = re.compile(r"[A-Za-z][A-Za-z'’]{3,}")
STOP = {"with", "after", "from", "that", "this", "have", "will", "into", "over", "about", "what", "their",
        "they", "says", "said", "more", "than", "when", "were", "been", "amid", "could", "would", "your", "here",
        "live", "updates", "news", "just", "year", "years", "first"}
BREAKING_MARKERS = ("breaking", "live updates", "live:", "developing")

# Topics a slot can leave out with `avoid: [death]`. Matched against the headline and summary.
AVOID = {
    "death": re.compile(
        r"\b(die[sd]?|dying|dead|deaths?|deadly|kill(?:s|ed|ing|ings|er|ers)?|murder\w*|homicid\w*|fatal\w*|"
        r"slain|shoot(?:s|ing|ings|er)?|shot dead|gun(?:man|men|fire)|massacre\w*|obituar\w*|funeral\w*|"
        r"mourn\w*|pass(?:es|ed)? away|suicid\w*|overdos\w*|execut(?:ed|ion|ions)|casualt\w*|bod(?:y|ies)|"
        r"stabb\w*|bombing\w*|remains|in memoriam|remembering|life and legacy|rip)\b", re.I),
}


def avoided(item: dict, topics: list[str]) -> bool:
    text = f"{item.get('title', '')} {(item.get('summary') or '')[:240]}"
    return any(AVOID[t].search(text) for t in topics if t in AVOID)


def _words(t: str) -> set[str]:
    return {w.lower().strip("'’") for w in _WORD.findall(t)} - STOP


def _clean(s: str) -> str:
    s = re.sub(r"\s+", " ", _TAG.sub(" ", html.unescape(s or ""))).strip()
    return re.sub(r"(?<=[a-z]),(?=[A-Z])", ", ", s)  # feeds sometimes drop the space: "Majors,Star"


def _epoch(s: str) -> int | None:
    """RSS (RFC 822) or Atom (ISO 8601) date -> epoch seconds."""
    try:
        d = parsedate_to_datetime(s)
    except (TypeError, ValueError):
        try:
            d = datetime.fromisoformat(s.strip())
        except ValueError:
            return None
    return int((d if d.tzinfo else d.replace(tzinfo=timezone.utc)).timestamp())


def parse_feed(raw: bytes, limit: int = 30) -> list[dict]:
    """RSS 2.0 and Atom entries as {title, summary, ts}."""
    out = []
    for e in ET.fromstring(raw).iter():
        if e.tag.rsplit("}", 1)[-1] not in ("item", "entry"):
            continue
        f: dict[str, str] = {}
        for c in e:  # first of each child tag, namespaces dropped
            f.setdefault(c.tag.rsplit("}", 1)[-1], "".join(c.itertext()))
        when = f.get("pubDate") or f.get("published") or f.get("date") or f.get("updated")
        out.append({"title": f.get("title", ""), "ts": _epoch(when) if when else None,
                    "summary": f.get("description") or f.get("summary") or f.get("content", "")})
        if len(out) == limit:
            break
    return out


def ago(ts: int | None, ctx) -> str:
    """'12m ago', '3h ago', then the time: when a story was published."""
    if not ts:
        return ""
    d = datetime.fromtimestamp(ts, ctx.tz)
    mins = (ctx.now - d).total_seconds() / 60
    if 0 <= mins < 60:
        return f"{max(1, round(mins))}m ago"
    if 0 <= mins < 12 * 60:
        return f"{round(mins / 60)}h ago"
    return hm(d) if d.date() == ctx.now.date() else d.strftime("%a ") + hm(d)


def draw_list(c: Canvas, box: Box, items: list[dict], ctx) -> None:
    """Headlines (up to two lines each) with 'Source · 3h ago' under each, as many as fit."""
    y = box.y
    for it in items:
        lines = c.wrap(it["title"], "callout_strong", box.w, max_lines=2)
        need = 21 * len(lines) + 25
        if y + need > box.b + 4:
            break
        for i, ln in enumerate(lines):
            c.text(box.x, y + 18 + i * 21, ln, "callout_strong")
        meta_y = y + 18 + len(lines) * 21
        x = box.x
        if it.get("breaking"):
            x = c.badge(x, meta_y - 1, "Breaking", "caption", pad_x=7, pad_y=3).r + 7
        c.text(x, meta_y, " · ".join(v for v in (it["source"], ago(it.get("ts"), ctx)) if v), "footnote")
        y += need


class FeedSpec(Module.Options):
    name: str
    url: str


@register("news")
class News(Module):
    """Headlines from RSS feeds, clustered across sources so big stories rise; breaking-news detection.

    Variants: ticker (a rotating headline capsule; `only_breaking: true` hides it
    unless there's breaking news), briefing (lead story + list), list.
    """

    ttl = 300
    icon = "newspaper"

    class Options(Module.Options):
        feeds: list[FeedSpec]
        title: str = "Headlines"
        breaking_minutes: int = 90      # how recent a story must be to count as breaking
        breaking_sources: int = 4       # ...and how many outlets must carry it (2 if a feed marks it breaking)
        ticker_items: int = 6
        ticker_seconds: int = 60

    async def fetch(self, ctx):
        async def one(f: FeedSpec):
            try:
                entries = parse_feed((await fetch.get(ctx.http, f.url, retries=1)).content)
            except Exception:  # noqa: BLE001 - one dead or broken feed shouldn't empty the tile
                return []
            items = []
            for e in entries:
                title, source = _clean(e["title"]), f.name
                if " - " in title and "news.google" in f.url:  # Google News: "Headline - Publisher"
                    title, source = title.rsplit(" - ", 1)
                items.append({"title": title, "source": source, "ts": e["ts"], "summary": _clean(e["summary"])[:400]})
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
            n_src = len(cl["sources"])
            breaking = age_min <= self.options.breaking_minutes and (
                n_src >= self.options.breaking_sources or (marked and n_src >= 2))
            # importance: corroboration first, decayed by age
            score = len(cl["sources"]) * 3 + max(0.0, 6 - age_min / 60) + (10 if breaking else 0)
            out.append({**it, "sources": sorted(cl["sources"]), "breaking": breaking, "score": round(score, 2)})
        out.sort(key=lambda i: -i["score"])
        return {"items": out[:40]}

    # ------------------------------------------------------------------ render
    def has_card(self, slot) -> bool:
        return slot.get("variant", "ticker") != "ticker"  # the ticker is its own capsule

    def _items(self, data, ctx) -> list[dict]:
        """The stories this slot shows: `avoid` topics left out, `only_breaking` honoured."""
        items = data["items"]
        avoid = ctx.slot.get("avoid") or []
        if avoid:
            items = [i for i in items if not avoided(i, avoid)]
        if ctx.slot.get("only_breaking"):
            items = [i for i in items if i["breaking"]]
        return items

    def visible(self, data, ctx) -> bool:
        return bool(self._items(data, ctx))

    def render(self, c: Canvas, box: Box, data, ctx) -> None:
        v = ctx.slot.get("variant", "ticker")
        {"ticker": self._ticker, "briefing": self._briefing, "list": self._list}[v](c, box, data, ctx)

    def _ticker(self, c: Canvas, box: Box, data, ctx) -> None:
        """A capsule under the page that rotates through the top stories (on the device, every minute)."""
        items = self._items(data, ctx)[: self.options.ticker_items]
        frames = []
        for it in items:
            f = Canvas(box.w, box.h)
            outer = Box(0, 0, box.w, box.h)
            bl = box.h // 2 + f.cap_height("callout_strong") // 2
            ink = WHITE if it["breaking"] else BLACK
            if it["breaking"]:
                f.capsule(outer, fill=BLACK)
                b = f.badge(10, bl - 1, "Breaking", "caption", pad_x=9, invert=False)
            else:
                f.capsule(outer, fill=WHITE, outline=BLACK, width=2)
                b = f.badge(10, bl - 1, "Latest", "caption", pad_x=9)
            meta = " · ".join(x for x in (it["source"], ago(it.get("ts"), ctx)) if x)
            mw = f.text(box.w - 18, bl, meta, "footnote", anchor="rs", fill=ink)
            f.text(b.r + 12, bl, it["title"], "callout_strong", max_width=box.w - b.r - mw - 44, fill=ink)
            frames.append(f.to_1bit())
        if frames:
            c.image.paste(frames[0].convert("L"), (box.x, box.y))
            ctx.live.cycle(box, frames, every=self.options.ticker_seconds)

    def _briefing(self, c: Canvas, box: Box, data, ctx) -> None:
        items = self._items(data, ctx)
        inner = self.header(c, box, self.options.title)
        if not items:
            return
        lead = items[0]
        y = inner.y - 4
        for i, ln in enumerate(c.wrap(lead["title"], "title2", inner.w, max_lines=3)):
            y += 27
            c.text(inner.x, y, ln, "title2")
        y += 22
        x = inner.x
        if lead["breaking"]:
            x = c.badge(x, y - 1, "Breaking", "caption", pad_x=8).r + 8
        c.text(x, y, " · ".join(lead["sources"][:3] + [ago(lead.get("ts"), ctx)]), "footnote_strong")
        summary = lead.get("summary") or ""
        if summary and len(_words(summary[: len(lead["title"]) + 20]) & _words(lead["title"])) >= 0.6 * max(
                1, len(_words(lead["title"]))):
            summary = ""  # aggregators repeat the headline as the summary
        lead = {**lead, "summary": summary}
        if lead.get("summary"):
            for ln in c.wrap(lead["summary"], "callout", inner.w, max_lines=2):
                y += 21
                c.text(inner.x, y, ln, "callout")
        y += 16
        c.hline(inner.x, inner.r, y, 1)
        draw_list(c, Box(inner.x, y + 4, inner.w, inner.b - y - 4), items[1:], ctx)

    def _list(self, c: Canvas, box: Box, data, ctx) -> None:
        inner = self.header(c, box, self.options.title)
        draw_list(c, Box(inner.x, inner.y - 6, inner.w, inner.h + 6), self._items(data, ctx), ctx)
