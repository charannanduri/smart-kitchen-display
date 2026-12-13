from __future__ import annotations

import math
from datetime import date, datetime, timedelta, timezone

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

    class Options(Module.Options):
        countdowns: list[Countdown] = []
        holidays: bool = True
        show: int = 3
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
        y = inner.y
        icons.moon_phase(c, Box(inner.x, y + 2, 38, 38), phase)
        c.text(inner.x + 50, y + 16, name, "body_strong")
        full = "Full moon tonight" if to_full < 1 else f"Full moon in {round(to_full)} days"
        c.text(inner.x + 50, y + 36, full, "small")
        y += 54
        rise, sset = sun_times(now.date(), loc.latitude, loc.longitude, ctx.tz)
        if rise and sset:
            r2, s2 = sun_times(now.date() - timedelta(days=1), loc.latitude, loc.longitude, ctx.tz)
            length = sset - rise
            delta = round(((sset - rise) - (s2 - r2)).total_seconds() / 60) if r2 and s2 else 0
            hm = lambda d: f"{d.hour % 12 or 12}:{d.minute:02d}"
            icons.glyph(c, Box(inner.x + 4, y - 4, 26, 26), "sunrise")
            c.text(inner.x + 50, y + 14, f"{hm(rise)} – {hm(sset)}", "body_strong")
            h, m = divmod(int(length.total_seconds() // 60), 60)
            sign = "+" if delta > 0 else "−" if delta < 0 else "±"
            c.text(inner.x + 50, y + 34, f"{h}h {m:02d}m of daylight ({sign}{abs(delta)}m)", "small")
            y += 52
        c.hline(inner.x, inner.r, y, 1)
        y += 8
        for days, n in self._upcoming(now.date())[: self.options.show]:
            if y + 36 > inner.b + 8:
                break
            if days == 0:
                w = c.text(inner.x, y + 30, "Today", "title")
                c.text(inner.x + w + 10, y + 30, n, "body_strong", max_width=inner.r - inner.x - w - 10)
            else:
                # big serif number; the name over a small "days" caption beside it
                c.text(inner.x + 44, y + 32, str(days), "headline", anchor="rs")
                c.text(inner.x + 54, y + 15, n, "body_strong", max_width=inner.r - inner.x - 54)
                c.text(inner.x + 54, y + 32, "day away" if days == 1 else "days away", "small")
            y += 40
