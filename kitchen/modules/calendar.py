from __future__ import annotations

import os
import re
from datetime import datetime, time, timedelta

import icalendar
import recurring_ical_events

from kitchen import Box, Canvas, Module, SetupNeeded, fetch, register
from kitchen.module import hm
from kitchen.render.theme import HEADER_H


def _local(v, tz) -> tuple[datetime, bool]:
    """(aware datetime, is_all_day) from an ical date/datetime."""
    if isinstance(v, datetime):
        return (v.replace(tzinfo=tz) if v.tzinfo is None else v.astimezone(tz)), False
    return datetime.combine(v, time.min, tz), True


_GEO = re.compile(r"geo:\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)")


def _geo(ev) -> list[float] | None:
    """[lat, lon] of an event's place: Apple Calendar's map pin, or the standard GEO property."""
    g = ev.get("GEO")
    if g is not None:
        try:
            return [float(g.latitude), float(g.longitude)]
        except (AttributeError, TypeError, ValueError):
            pass
    pin = ev.get("X-APPLE-STRUCTURED-LOCATION")
    if pin is not None:
        m = _GEO.search(str(pin))
        if m:
            return [float(m[1]), float(m[2])]
    return None


_EVENT = re.compile(r"BEGIN:VEVENT.*?END:VEVENT\r?\n", re.S)
_DATES = re.compile(r"^(?:DTSTART|DTEND|RECURRENCE-ID)[^:\r\n]*:(\d{8})", re.M)


def _drop_past(text: str, since: str) -> str:
    """Remove one-off events that ended before `since` (YYYYMMDD) before parsing: most of a
    long-lived calendar is history, and parsing it is the slow part. Repeating events stay."""
    def keep(m: re.Match) -> str:
        ev = m.group(0)
        return ev if "\nRRULE" in ev or "\nRDATE" in ev or any(d >= since for d in _DATES.findall(ev)) else ""
    return _EVENT.sub(keep, text)


@register("calendar")
class Calendar(Module):
    """Upcoming appointments from any iCal/webcal feed (iCloud, Google, Outlook...).

    Hidden when nothing is coming up in the slot's window, so other tiles can expand.
    """

    ttl = 600
    icon = "calendar"
    private = True

    class Options(Module.Options):
        urls: str | list[str] = ""        # webcal:// or https:// .ics links; a secret, comma separated
        days: int = 7                     # how far ahead to fetch; a slot can show fewer with `days: 2`
        title: str = "Up Next"

    def _urls(self) -> list[str]:
        u = self.options.urls
        items = u if isinstance(u, list) else re.split(r"[\s,]+", u or "")
        return [x.replace("webcal://", "https://", 1) for x in items if x.strip()]

    async def fetch(self, ctx):
        urls = self._urls()
        if not urls:
            if os.environ.get("KITCHEN_DEMO"):
                return self.demo(ctx)
            raise SetupNeeded("Add your iCloud calendar's public link as the ICLOUD_CALENDAR_URL secret.")
        start = datetime.combine(ctx.now.date(), time.min, ctx.tz)
        end = start + timedelta(days=self.options.days + 1)
        events = []
        for url in urls:
            text = await fetch.get_text(ctx.http, url)
            cal = icalendar.Calendar.from_ical(_drop_past(text, (start - timedelta(days=2)).strftime("%Y%m%d")))
            cal_name = str(cal.get("X-WR-CALNAME", ""))
            for ev in recurring_ical_events.of(cal).between(start, end):
                if str(ev.get("STATUS", "")).upper() == "CANCELLED":
                    continue
                s, all_day = _local(ev.decoded("DTSTART"), ctx.tz)
                e_raw = ev.get("DTEND")
                e = _local(ev.decoded("DTEND"), ctx.tz)[0] if e_raw else s + (timedelta(days=1) if all_day else timedelta(hours=1))
                events.append({"title": str(ev.get("SUMMARY", "(untitled)")).strip(), "start": s.isoformat(),
                               "end": e.isoformat(), "all_day": all_day,
                               "location": str(ev.get("LOCATION", "")).split("\n")[0].strip(), "cal": cal_name,
                               "geo": _geo(ev)})
        events.sort(key=lambda e: (e["start"], not e["all_day"]))
        return {"events": events}

    def demo(self, ctx):
        d0 = datetime.combine(ctx.now.date(), time.min, ctx.tz)
        mk = lambda day, h, m, title, dur=60, all_day=False: {
            "title": title, "start": (d0 + timedelta(days=day, hours=h, minutes=m)).isoformat(),
            "end": (d0 + timedelta(days=day, hours=h, minutes=m + dur)).isoformat(), "all_day": all_day,
            "location": "", "cal": "Demo", "geo": None}
        dinner = {**mk(0, 18, 30, "Dinner with Priya & Sam"), "location": "Logan Square",
                  "geo": [41.9217, -87.7076]}
        return {"events": [
            dinner, mk(0, 20, 0, "Bears vs Packers watch party", 180),
            mk(1, 0, 0, "Recycling pickup", 1440, True), mk(1, 9, 30, "Dentist — Dr. Alvarez"),
            mk(1, 17, 15, "Yoga"), mk(2, 12, 0, "Lunch with Mom"), mk(3, 19, 0, "Book club"),
        ]}

    # ------------------------------------------------------------------ render
    ROW_H = 26
    GROUP_H = 24

    def _upcoming(self, data, ctx) -> list[tuple[datetime, datetime, dict]]:
        """Events not yet over, within the slot's window (`days`: 1 = today, 2 = today and tomorrow...)."""
        days = int(ctx.slot.get("days", self.options.days))
        horizon = datetime.combine(ctx.now.date() + timedelta(days=days), time.min, ctx.tz)
        out = []
        for e in data["events"]:
            s, en = datetime.fromisoformat(e["start"]), datetime.fromisoformat(e["end"])
            if en > ctx.now and s < horizon:
                out.append((s, en, e))
        return out

    def _plan(self, events, ctx) -> list[tuple[str, object]]:
        """Rows to draw: ('group', label) and ('event', (s, en, e))."""
        today = ctx.now.date()
        days = {max(s.date(), today) for s, _, _ in events}
        label_all = len(days) > 1 or (days and min(days) != today)
        rows: list[tuple[str, object]] = []
        last = None
        for ev in events:
            d = max(ev[0].date(), today)
            if label_all and d != last:
                rows.append(("group", "Today" if d == today else "Tomorrow" if d == today + timedelta(days=1)
                             else f"{d.strftime('%A')}, {d.strftime('%b')} {d.day}"))
                last = d
            rows.append(("event", ev))
        return rows

    def visible(self, data, ctx) -> bool:
        return bool(self._upcoming(data, ctx))

    def urgent(self, data, ctx) -> bool:
        """An event (not all day) under way or starting within the hour."""
        return any(not e["all_day"] and s - ctx.now <= timedelta(hours=1) for s, _, e in self._upcoming(data, ctx))

    def measure(self, c: Canvas, width: int, data, ctx):
        rows = self._plan(self._upcoming(data, ctx), ctx)
        h = lambda rs: HEADER_H + sum(self.GROUP_H if k == "group" else self.ROW_H for k, _ in rs) - 6
        ev_rows = [i for i, (k, _) in enumerate(rows) if k == "event"]
        keep = ev_rows[min(1, len(ev_rows) - 1)] if ev_rows else 0
        return (h(rows[: keep + 1]), h(rows))

    def render(self, c: Canvas, box: Box, data, ctx) -> None:
        now = ctx.now
        events = self._upcoming(data, ctx)
        today = now.date()
        n_today = sum(1 for s, _, _ in events if s.date() <= today)
        right = f"{n_today} today" if n_today > 1 else None
        inner = self.header(c, box, ctx.slot.get("title", self.options.title), right)
        time_r = inner.x + c.measure("12:30", "num_strong")             # right edge of the time
        title_x = time_r + 4 + c.measure("PM", "footnote") + 10
        y = inner.y - 6
        for kind, item in self._plan(events, ctx):
            step = self.GROUP_H if kind == "group" else self.ROW_H
            if y + step > inner.b + 4:
                break
            if kind == "group":
                c.text(inner.x, y + 17, str(item), "footnote_strong")
                y += step
                continue
            s, en, e = item
            bl = y + 18
            if e["all_day"]:
                c.text(inner.x, bl, "All day", "footnote_strong")
            elif s <= now:
                c.badge(inner.x, bl - 1, "Now", "caption", pad_x=8)
            else:
                c.text(time_r, bl, hm(s, ampm=False), "num_strong", anchor="rs")
                c.text(time_r + 4, bl, "AM" if s.hour < 12 else "PM", "footnote")
            title = e["title"]
            if e["all_day"] and (en.date() - s.date()).days > 1:
                title += f" (until {(en - timedelta(days=1)).strftime('%a')})"
            c.text(title_x, bl, title, "callout_strong", max_width=inner.r - title_x)
            y += step
