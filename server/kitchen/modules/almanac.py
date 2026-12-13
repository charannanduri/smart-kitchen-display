from __future__ import annotations

import math
from datetime import date, datetime, timedelta, timezone

from kitchen.module import hm
from kitchen import Box, Canvas, Module, register
from kitchen.render import icons

SYNODIC = 29.530588853
NEW_MOON_REF = datetime(2000, 1, 6, 18, 14, tzinfo=timezone.utc)
PHASES = ["New moon", "Waxing crescent", "First quarter", "Waxing gibbous", "Full moon", "Waning gibbous",
          "Last quarter", "Waning crescent"]


def moon(now: datetime) -> tuple[float, str, float]:
    """(phase 0..1, name, days until next full moon)."""
    age = ((now - NEW_MOON_REF).total_seconds() / 86400) % SYNODIC
    phase = age / SYNODIC
    name = PHASES[int((phase * 8) + 0.5) % 8]
    to_full = (0.5 - phase) * SYNODIC if phase < 0.5 else (1.5 - phase) * SYNODIC
    return phase, name, to_full


def sun_times(d: date, lat: float, lon: float, tz) -> tuple[datetime | None, datetime | None]:
    """NOAA sunrise equation (accurate to ~1 min)."""
    n = d.toordinal() - date(2000, 1, 1).toordinal() + 0.0008
    j_star = n - lon / 360
    m = (357.5291 + 0.98560028 * j_star) % 360
    c = 1.9148 * math.sin(math.radians(m)) + 0.02 * math.sin(math.radians(2 * m)) + 0.0003 * math.sin(math.radians(3 * m))
    lam = (m + c + 180 + 102.9372) % 360
    j_transit = 2451545.0 + j_star + 0.0053 * math.sin(math.radians(m)) - 0.0069 * math.sin(math.radians(2 * lam))
    decl = math.asin(math.sin(math.radians(lam)) * math.sin(math.radians(23.4397)))
    cos_w = (math.sin(math.radians(-0.833)) - math.sin(math.radians(lat)) * math.sin(decl)) / \
            (math.cos(math.radians(lat)) * math.cos(decl))
    if abs(cos_w) > 1:
        return None, None
    w = math.degrees(math.acos(cos_w))
    to_dt = lambda jd: datetime(2000, 1, 1, 12, tzinfo=timezone.utc) + timedelta(days=jd - 2451545.0)
    return to_dt(j_transit - w / 360).astimezone(tz), to_dt(j_transit + w / 360).astimezone(tz)


def _nth_weekday(y: int, m: int, weekday: int, n: int) -> date:
    d = date(y, m, 1)
    d += timedelta(days=(weekday - d.weekday()) % 7)
    return d + timedelta(weeks=n - 1)


def holidays(y: int) -> list[tuple[str, date]]:
    return [
        ("New Year's Day", date(y, 1, 1)), ("Valentine's Day", date(y, 2, 14)),
        ("St. Patrick's Day", date(y, 3, 17)), ("Mother's Day", _nth_weekday(y, 5, 6, 2)),
        ("Father's Day", _nth_weekday(y, 6, 6, 3)), ("Independence Day", date(y, 7, 4)),
        ("Halloween", date(y, 10, 31)), ("Thanksgiving", _nth_weekday(y, 11, 3, 4)),
        ("Christmas", date(y, 12, 25)), ("New Year's Eve", date(y, 12, 31)),
    ]


class Countdown(Module.Options):
    name: str
    date: str  # "MM-DD" (yearly) or "YYYY-MM-DD"


@register("almanac")
class Almanac(Module):
    """Moon phase, daylight, and countdowns to holidays and your own dates. No network needed."""

    icon = "moon"

    class Options(Module.Options):
        countdowns: list[Countdown] = []
        holidays: bool = True
        show: int = 3
        within_days: int = 45                 # only count down to dates this close
        title: str = "Almanac"

    async def fetch(self, ctx):
        return {}

    def _upcoming(self, today: date) -> list[tuple[int, str]]:
        out = []
        for y in (today.year, today.year + 1):
            if self.options.holidays:
                out += [(n, d) for n, d in holidays(y)]
            for cd in self.options.countdowns:
                parts = [int(p) for p in cd.date.split("-")]
                if len(parts) == 2:
                    out.append((cd.name, date(y, parts[0], parts[1])))
                elif y == today.year:
                    out.append((cd.name, date(*parts)))
        seen, res = set(), []
        for n, d in sorted(out, key=lambda x: x[1]):
            days = (d - today).days
            if days >= 0 and n not in seen:
                seen.add(n)
                res.append((days, n))
        return res

    def render(self, c: Canvas, box: Box, data, ctx) -> None:
        inner = self.header(c, box, self.options.title)
        now, loc = ctx.now, ctx.app.location
        phase, name, to_full = moon(now)
        y = inner.y - 2
        icons.moon_phase(c, Box(inner.x, y + 1, 34, 34), phase)
        c.text(inner.x + 46, y + 14, name, "callout_strong", max_width=inner.r - inner.x - 46)
        full = "Full moon tonight" if to_full < 1 else f"Full moon in {round(to_full)} days"
        c.text(inner.x + 46, y + 33, full, "subhead", max_width=inner.r - inner.x - 46)
        y += 48
        rise, sset = sun_times(now.date(), loc.latitude, loc.longitude, ctx.tz)
        if rise and sset:
            r2, s2 = sun_times(now.date() - timedelta(days=1), loc.latitude, loc.longitude, ctx.tz)
            length = sset - rise
            delta = round(((sset - rise) - (s2 - r2)).total_seconds() / 60) if r2 and s2 else 0
            icons.symbol(c, Box(inner.x + 2, y + 2, 30, 30), "sunrise")
            tw = inner.r - inner.x - 46
            c.text(inner.x + 46, y + 14, f"{hm(rise)} – {hm(sset)}", "callout_strong", max_width=tw)
            h, m = divmod(int(length.total_seconds() // 60), 60)
            sign = "+" if delta > 0 else "−" if delta < 0 else "±"
            long = f"{h}h {m:02d}m of daylight, {sign}{abs(delta)}m"
            c.text(inner.x + 46, y + 33, long if c.measure(long, "subhead") <= tw else f"{h}h {m:02d}m of daylight",
                   "subhead", max_width=tw)
            y += 48
        coming = [(d, n) for d, n in self._upcoming(now.date()) if d <= self.options.within_days]
        if not coming:
            return
        c.hline(inner.x, inner.r, y, 1)
        y += 4
        for days, n in coming[: self.options.show]:
            if y + 24 > inner.b + 6:
                break
            bl = y + 18
            when = "Today" if days == 0 else "Tomorrow" if days == 1 else f"{days} days"
            ww = c.text(inner.r, bl, when, "subhead", anchor="rs")
            c.text(inner.x, bl, n, "callout_strong", max_width=inner.r - inner.x - ww - 10)
            y += 25
