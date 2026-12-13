from __future__ import annotations

import os
import re
from datetime import date, datetime, time, timedelta

import icalendar
import recurring_ical_events

from kitchen import Box, Canvas, Module, SetupNeeded, fetch, register


def _local(v, tz) -> tuple[datetime, bool]:
    """(aware datetime, is_all_day) from an ical date/datetime."""
    if isinstance(v, datetime):
        return (v.replace(tzinfo=tz) if v.tzinfo is None else v.astimezone(tz)), False
    return datetime.combine(v, time.min, tz), True


def _fmt_time(d: datetime) -> tuple[str, str]:
    return f"{d.hour % 12 or 12}:{d.minute:02d}", ("a" if d.hour < 12 else "p")


@register("calendar")
class Calendar(Module):
    """Upcoming appointments from any iCal/webcal feed (iCloud, Google, Outlook...)."""

    ttl = 600

    class Options(Module.Options):
        urls: str | list[str] = ""        # webcal:// or https:// .ics links; a secret, comma separated
        days: int = 7
        title: str = "Up next"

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
            cal = icalendar.Calendar.from_ical(text)
            cal_name = str(cal.get("X-WR-CALNAME", ""))
            for ev in recurring_ical_events.of(cal).between(start, end):
                if str(ev.get("STATUS", "")).upper() == "CANCELLED":
                    continue
                s, all_day = _local(ev.decoded("DTSTART"), ctx.tz)
                e_raw = ev.get("DTEND")
                e = _local(ev.decoded("DTEND"), ctx.tz)[0] if e_raw else s + (timedelta(days=1) if all_day else timedelta(hours=1))
                events.append({"title": str(ev.get("SUMMARY", "(untitled)")).strip(), "start": s.isoformat(),
                               "end": e.isoformat(), "all_day": all_day,
                               "location": str(ev.get("LOCATION", "")).split("\n")[0].strip(), "cal": cal_name})
        events.sort(key=lambda e: (e["start"], not e["all_day"]))
        return {"events": events}

    def demo(self, ctx):
        d0 = datetime.combine(ctx.now.date(), time.min, ctx.tz)
        mk = lambda day, h, m, title, dur=60, all_day=False: {
            "title": title, "start": (d0 + timedelta(days=day, hours=h, minutes=m)).isoformat(),
            "end": (d0 + timedelta(days=day, hours=h, minutes=m + dur)).isoformat(), "all_day": all_day,
            "location": "", "cal": "Demo"}
        return {"events": [
            mk(0, 18, 30, "Dinner with Priya & Sam"), mk(0, 20, 0, "Bears vs Packers watch party", 180),
            mk(1, 0, 0, "Recycling pickup", 1440, True), mk(1, 9, 30, "Dentist — Dr. Alvarez"),
            mk(1, 17, 15, "Yoga"), mk(2, 12, 0, "Lunch with Mom"), mk(3, 19, 0, "Book club"),
        ]}

    # ------------------------------------------------------------------ render
    def render(self, c: Canvas, box: Box, data, ctx) -> None:
        now = ctx.now
        events = []
        for e in data["events"]:
            s, en = datetime.fromisoformat(e["start"]), datetime.fromisoformat(e["end"])
            if en <= now:
                continue
            events.append((s, en, e))
        today = now.date()
        n_today = sum(1 for s, en, e in events if s.date() <= today)
        right = "Nothing else today" if n_today == 0 and events else (f"{n_today} today" if n_today else None)
        inner = self.header(c, box, self.options.title, right)
        if not events:
            c.text(inner.x, inner.y + 20, "A clear week. Enjoy it.", "italic")
            return
        row_h = 23
        day_w, time_w = 80, 60
        y = inner.y + 15
        last_day = None
        rows = max(1, (inner.b - inner.y + 6) // row_h)
        shown = 0
        for s, en, e in events:
            if shown >= rows:
                break
            d = max(s.date(), today)
            if d != last_day:
                if last_day is not None:
                    c.dotted_hline(inner.x, inner.r, y - 17, 2)
                label = "Today" if d == today else "Tomorrow" if d == today + timedelta(days=1) else \
                    f"{d.strftime('%a')} {d.day}"
                c.text(inner.x, y, label, "italic_sm" if len(label) < 9 else "italic_sm", max_width=day_w - 6)
                last_day = d
            tx = inner.x + day_w
            if e["all_day"]:
                c.text(tx + time_w - 8, y, "All day", "small", anchor="rs")
            elif s <= now:
                c.text(tx + time_w - 8, y, "Now", "small_strong", anchor="rs")
            else:
                hm, ap = _fmt_time(s)
                w = c.text(tx + time_w - 8, y, ap, "small", anchor="rs")
                c.text(tx + time_w - 8 - w - 1, y, hm, "num_strong", anchor="rs")
            title = e["title"]
            if e["all_day"] and (en.date() - s.date()).days > 1:
                title += f"  (until {(en - timedelta(days=1)).strftime('%a')})"
            c.text(tx + time_w, y, title, "body", max_width=inner.r - tx - time_w)
            y += row_h
            shown += 1
