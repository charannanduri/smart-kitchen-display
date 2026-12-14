"""Ride: when to leave for your next appointment, and a code to book the car.

Uber and Lyft don't let personal projects read ride prices or trips, so this
works from what the dashboard already knows: a calendar event with a map pin
(Apple Calendar adds one when you pick a place) that's too far to walk to. The
tile appears `show_minutes` before you'd need to leave and goes away once the
event starts. The drive time is a city-traffic estimate from the distance; the
QR code opens the Uber (or Lyft) app with the destination filled in.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta
from typing import Literal
from urllib.parse import quote

from kitchen import Box, Canvas, Module, register
from kitchen.module import hm
from kitchen.render.theme import HEADER_H


def miles_between(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 3958.8 * 2 * math.asin(math.sqrt(h))


def qr(c: Canvas, x: int, y: int, data: str, module: int = 2) -> int:
    """Draw a QR code (with a 2-module quiet zone); returns its size in pixels."""
    import segno

    m = segno.make(data, error="l", micro=False).matrix
    n = len(m)
    q = 2 * module
    for r, row in enumerate(m):
        for col, v in enumerate(row):
            if v:
                c.image.paste(0, (x + q + col * module, y + q + r * module,
                                  x + q + (col + 1) * module, y + q + (r + 1) * module))
    return n * module + 2 * q


def qr_size(data: str, module: int = 2) -> int:
    import segno

    return (len(segno.make(data, error="l", micro=False).matrix) + 4) * module


@register("ride")
class Ride(Module):
    """When to leave for a calendar event too far to walk, with a QR code to book an Uber or Lyft."""

    icon = "car"
    ttl = 300

    class Options(Module.Options):
        title: str = "Ride"
        calendar: str = "calendar"          # module ids this tile reads from
        weather: str = "weather"
        app: Literal["uber", "lyft"] = "uber"
        lookahead_minutes: int = 180        # events starting within this window
        show_minutes: int = 45              # appear this long before you'd need to leave
        min_miles: float = 1.0              # closer than this, you'd walk
        max_miles: float = 60.0
        mph: float = 17.0                   # door-to-door city driving speed
        pickup_minutes: int = 6             # waiting for the car to arrive
        qr: bool = True

    def uses(self) -> list[str]:
        return [self.options.calendar, self.options.weather]

    async def fetch(self, ctx):
        return {}  # everything comes from the calendar and weather modules

    # ------------------------------------------------------------------ the next trip
    def trip(self, ctx) -> dict | None:
        o = self.options
        cal = ctx.peers.get(o.calendar) or {}
        home = (ctx.app.location.latitude, ctx.app.location.longitude)
        for e in cal.get("events") or []:
            if e.get("all_day") or not e.get("geo"):
                continue
            start = datetime.fromisoformat(e["start"])
            to_start = (start - ctx.now).total_seconds() / 60
            if to_start < 5:
                continue                    # already started
            if to_start > o.lookahead_minutes:
                return None
            miles = miles_between(home, tuple(e["geo"]))
            if not o.min_miles <= miles <= o.max_miles:
                continue
            drive = round(4 + miles * 1.3 / o.mph * 60)   # streets aren't straight lines
            leave = start - timedelta(minutes=drive + o.pickup_minutes)
            if (leave - ctx.now).total_seconds() / 60 > o.show_minutes:
                return None                 # too early to think about it
            return {"event": e, "start": start, "miles": miles, "drive": drive, "leave": leave}
        return None

    def _why(self, ctx) -> str:
        """A reason to skip the walk, from the weather module, if there is one."""
        from kitchen.modules.weather import _f, _kind

        w = ctx.peers.get(self.options.weather)
        if not w:
            return ""
        cur, h = w.get("current") or {}, w.get("hourly") or {}
        falling = _kind(cur.get("weather_code"))
        if falling:
            return f"It's {'snowing' if falling == 'snow' else 'raining' if falling in ('rain', 'drizzle') else falling}."
        imperial = ctx.app.display.units == "imperial"
        feels = cur.get("apparent_temperature")
        if feels is not None and _f(feels, imperial) <= 15:
            return f"It feels like {round(feels)}° out."
        key = ctx.now.strftime("%Y-%m-%dT%H:00")
        soon = [i for i, t in enumerate(h.get("time") or []) if t >= key][:3]
        if any((h["precipitation_probability"][i] or 0) >= 50 for i in soon):
            return "Rain is likely soon." if _f(h["temperature_2m"][soon[0]] or 40, imperial) > 32 else "Snow is likely soon."
        return ""

    def _link(self, e: dict) -> str:
        lat, lon = e["geo"]
        name = quote((e.get("location") or e.get("title") or "")[:40])
        if self.options.app == "lyft":
            return f"https://lyft.com/ride?id=lyft&destination[latitude]={lat:.5f}&destination[longitude]={lon:.5f}"
        return (f"https://m.uber.com/ul/?action=setPickup&pickup=my_location&dropoff[latitude]={lat:.5f}"
                f"&dropoff[longitude]={lon:.5f}&dropoff[nickname]={name}")

    # ------------------------------------------------------------------ layout
    def visible(self, data, ctx) -> bool:
        return self.trip(ctx) is not None

    def measure(self, c: Canvas, width: int, data, ctx):
        t = self.trip(ctx)
        if not t:
            return None
        q = qr_size(self._link(t["event"])) + 14 if self.options.qr else 0
        return (HEADER_H + 74, max(HEADER_H + 96, q + 4))

    def render(self, c: Canvas, box: Box, data, ctx) -> None:
        t = self.trip(ctx)
        if not t:
            return
        e = t["event"]
        link = self._link(e)
        q = qr_size(link) if self.options.qr and box.h >= qr_size(link) + 12 else 0
        if q:  # the code sits on the right, the quiet zone tucked into the card's padding
            qx = box.r - q + 4
            qr(c, qx, box.y - 2, link)
            c.text(qx + q // 2, box.y + q + 9, f"Scan for {self.options.app.capitalize()}", "caption", anchor="ms")
            box = Box(box.x, box.y, box.w - q - 4, box.h)
        inner = self.header(c, box, self.options.title, hm(t["start"]))
        y = inner.y + 6
        c.text(inner.x, y + 10, e.get("title", ""), "callout_strong", max_width=inner.w)
        where = " · ".join(x for x in (e.get("location"), f"{t['miles']:.1f} mi") if x)
        c.text(inner.x, y + 29, where, "footnote", max_width=inner.w)
        # leave by ... and a countdown the display keeps current between builds
        bl = y + 58
        w = c.text(inner.x, bl, f"Leave by {hm(t['leave'])}", "headline")
        ctx.live.countdown(Box(inner.x + w + 8, bl - 18, max(0, inner.r - inner.x - w - 8), 24), bl,
                           [int(t["leave"].timestamp())], style="headline", unit_style="footnote_strong",
                           max=1, due="Now", empty="Now", align="right")
        why = self._why(ctx)
        note = f"About {t['drive']} min by car." + (f" {why}" if why else "")
        if inner.b >= bl + 20:
            c.text(inner.x, bl + 20, note, "footnote", max_width=inner.w)
