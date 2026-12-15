from __future__ import annotations

import asyncio
import math
from datetime import datetime, timedelta

from kitchen import Box, Canvas, Module, fetch, register
from kitchen.module import hm, hour_label, when
from kitchen.render import icons
from kitchen.render.canvas import INK, PAPER
from kitchen.render.components import CHIP_H, chip, chip_width
from kitchen.render.layout import when_ok
from kitchen.render.theme import style

WMO = {
    0: "Clear", 1: "Mostly Clear", 2: "Partly Cloudy", 3: "Cloudy", 45: "Fog", 48: "Freezing Fog",
    51: "Light Drizzle", 53: "Drizzle", 55: "Heavy Drizzle", 56: "Freezing Drizzle", 57: "Freezing Drizzle",
    61: "Light Rain", 63: "Rain", 65: "Heavy Rain", 66: "Freezing Rain", 67: "Freezing Rain",
    71: "Light Snow", 73: "Snow", 75: "Heavy Snow", 77: "Snow Grains", 80: "Showers", 81: "Rain Showers",
    82: "Heavy Showers", 85: "Snow Showers", 86: "Heavy Snow Showers", 95: "Thunderstorms",
    96: "Storms with Hail", 99: "Storms with Hail",
}


def _kind(code) -> str | None:
    """What's falling, in words, for the summary sentence."""
    code = int(code or 0)
    if code in (56, 57, 66, 67):
        return "freezing rain"
    if 51 <= code <= 55:
        return "drizzle"
    if 61 <= code <= 65 or 80 <= code <= 82:
        return "rain"
    if 71 <= code <= 77 or code in (85, 86):
        return "snow"
    if code >= 95:
        return "storms"
    return None


def _t(v) -> str:
    return "–" if v is None else f"{round(v)}°"


def _f(v: float, imperial: bool) -> float:
    """°F, so thresholds can be written once."""
    return v if imperial else v * 9 / 5 + 32


DIRS = ["north", "northeast", "east", "southeast", "south", "southwest", "west", "northwest"]


def _dir(deg) -> str:
    return DIRS[round((deg or 0) / 45) % 8]


def _uv_level(uv: float) -> str:
    return "Low" if uv < 3 else "Moderate" if uv < 6 else "High" if uv < 8 else "Very High" if uv < 11 else "Extreme"


def _aqi_level(a: float) -> str:
    return ("Good" if a <= 50 else "Moderate" if a <= 100 else "Unhealthy for Some" if a <= 150
            else "Unhealthy" if a <= 200 else "Very Unhealthy" if a <= 300 else "Hazardous")


def _amount(v: float, imperial: bool) -> str:
    if imperial:
        return "0″" if v < 0.005 else f"{v:.2f}″" if v < 0.1 else f"{v:.1f}″"
    return "0 mm" if v < 0.05 else f"{v:.1f} mm" if v < 1 else f"{v:.0f} mm"


def fit_sentences(c: Canvas, parts: list[str], st: str, width: int, lines: int = 2) -> list[str]:
    """As many of `parts` (most important first) as fit in `lines` lines."""
    text = parts[0]
    for p in parts[1:]:
        if len(c.wrap(f"{text} {p}", st, width)) <= lines:
            text = f"{text} {p}"
    return c.wrap(text, st, width, max_lines=lines)


# Small Apple Weather-style tiles: variant: tile, tile: <kind>
TILES = {
    "feels_like": ("thermometer", "Feels Like"), "precipitation": ("umbrella", "Precipitation"),
    "wind": ("wind", "Wind"), "humidity": ("drop", "Humidity"), "uv": ("sun", "UV Index"),
    "sun": ("sunset", "Sunset"), "air": ("cloud", "Air Quality"), "visibility": ("cloud", "Visibility"),
    "pressure": (None, "Pressure"),
}
NOTE_LINE = 21



INTENSITY = {"Heavy", "Light", "Moderate", "Slight", "Dense", "Violent"}  # dropped when space is short

def _dashed(dr, pts: list[tuple[float, float]], dash: float, gap: float, width: float) -> None:
    """A dashed polyline: `dash` drawn, `gap` skipped, all along the path."""
    on, left = True, dash
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        seg = math.hypot(x1 - x0, y1 - y0)
        t = 0.0
        while seg - t > 1e-6:
            step = min(left, seg - t)
            if on:
                a, b = t / seg, (t + step) / seg
                dr.line([(x0 + (x1 - x0) * a, y0 + (y1 - y0) * a), (x0 + (x1 - x0) * b, y0 + (y1 - y0) * b)],
                        fill=INK, width=round(width))
            t += step
            left -= step
            if left <= 1e-6:
                on = not on
                left = dash if on else gap

@register("weather")
class Weather(Module):
    """Current conditions with a plain-language outlook, the week, and the next hours.

    Open-Meteo (no key needed), plus US National Weather Service alerts. Variants:
      now      current conditions (no card); in the morning, what to wear
      week     a 7-day strip;  daily   a 7-day list with temperature ranges
      hourly   the next hours in columns;  chart   a 24-hour temperature curve
      tile     one detail, like Apple Weather's: `tile:` feels_like, precipitation,
               wind, humidity, uv, sun, air, visibility or pressure
    """

    ttl = 600
    icon = "sun"

    class Options(Module.Options):
        alerts: bool = True                      # US National Weather Service warnings
        air_quality: bool = True
        gust_mph: int = 25                       # show a wind chip from this gust speed
        aqi_from: int = 100                      # show an air-quality chip from this US AQI
        uv_from: int = 6                         # show a UV chip from this index (daytime)
        wear: bool = True                        # what-to-wear advice under current conditions...
        wear_hours: str = "05:00-11:00"          # ...at these times
        tomorrow_hours: str = "18:00-23:59"      # ...and for tomorrow, at these

    async def fetch(self, ctx):
        loc, units = ctx.location, ctx.app.display.units
        imperial = units == "imperial"
        params = {
            "latitude": loc.latitude, "longitude": loc.longitude, "timezone": ctx.app.display.timezone,
            "current": "temperature_2m,apparent_temperature,relative_humidity_2m,dew_point_2m,is_day,weather_code,"
                       "wind_speed_10m,wind_direction_10m,wind_gusts_10m,precipitation,pressure_msl,visibility,"
                       "uv_index",
            "hourly": "temperature_2m,apparent_temperature,precipitation_probability,precipitation,weather_code,"
                      "is_day,uv_index,wind_gusts_10m",
            "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,"
                     "precipitation_sum,snowfall_sum,sunrise,sunset,uv_index_max,daylight_duration",
            "forecast_days": 8, "forecast_hours": 72,  # enough for tomorrow, from tonight's last steps
            "temperature_unit": "fahrenheit" if imperial else "celsius",
            "wind_speed_unit": "mph" if imperial else "kmh",
            "precipitation_unit": "inch" if imperial else "mm",
        }
        async def optional(on: bool, url: str, **kw) -> dict:  # garnish: never fails the tile
            try:
                return await fetch.get_json(ctx.http, url, retries=0, **kw) if on else {}
            except Exception:  # noqa: BLE001
                return {}

        data, aq, al = await asyncio.gather(
            fetch.get_json(ctx.http, "https://api.open-meteo.com/v1/forecast", params=params),
            optional(self.options.air_quality, "https://air-quality-api.open-meteo.com/v1/air-quality",
                     params={"latitude": loc.latitude, "longitude": loc.longitude, "current": "us_aqi"}),
            optional(self.options.alerts, "https://api.weather.gov/alerts/active",
                     params={"point": f"{loc.latitude:.4f},{loc.longitude:.4f}"},
                     headers={"Accept": "application/geo+json"}))
        alerts = [f.get("properties", {}) for f in al.get("features", [])[:3]]
        return {"current": data["current"], "hourly": data["hourly"], "daily": data["daily"],
                "aqi": aq.get("current", {}).get("us_aqi"),
                "alerts": [{"event": p.get("event"), "ends": p.get("ends") or p.get("expires"),
                            "severity": p.get("severity")} for p in alerts]}

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _hours(d, now: datetime) -> list[int]:
        h = d["hourly"]
        key = now.strftime("%Y-%m-%dT%H:00")
        return [i for i, t in enumerate(h["time"]) if t >= key]

    @staticmethod
    def _day(d, day) -> int | None:
        """Index of a date in the daily forecast."""
        try:
            return d["daily"]["time"].index(day.isoformat())
        except ValueError:
            return None

    def _falling(self, d, now: datetime, observed: bool) -> str | None:
        """What's falling at `now`: the observation at build time, later the forecast for that hour."""
        if observed:
            return _kind(d["current"]["weather_code"])
        idx = self._hours(d, now)
        return _kind(d["hourly"]["weather_code"][idx[0]]) if idx and self._wet(d, idx[0]) else None

    @staticmethod
    def _wet(d, i: int) -> bool:
        h = d["hourly"]
        p = h["precipitation_probability"][i] or 0
        return p >= 50 or (_kind(h["weather_code"][i]) is not None and p >= 35)

    def outlook(self, d, now: datetime, observed: bool = True) -> str | None:
        """One sentence about what's next, like Apple Weather's: 'Rain likely around 3 PM.'
        Never about what's already past; in the evening, about tomorrow."""
        h, daily = d["hourly"], d["daily"]
        idx = self._hours(d, now)[:13]
        if not idx:
            return None
        at = lambda i: datetime.fromisoformat(h["time"][i])
        falling = self._falling(d, now, observed)
        if falling:
            for i in idx[1:]:
                if not self._wet(d, i):
                    return f"{falling.capitalize()} ending {when(at(i), now)}."
            return f"{falling.capitalize()} continuing for the next several hours."
        for n, i in enumerate(idx[:12]):
            if self._wet(d, i):
                what = self._what(d, i).capitalize()
                return f"{what} starting soon." if n <= 1 else f"{what} likely {when(at(i), now)}."
        k = self._day(d, now.date())
        if k is None or k + 1 >= len(daily["time"]):
            return None
        hi0, hi1 = daily["temperature_2m_max"][k], daily["temperature_2m_max"][k + 1]
        if hi0 is not None and hi1 is not None:
            if hi1 - hi0 <= -10:
                return f"Much colder tomorrow, with a high of {_t(hi1)}."
            if hi1 - hi0 >= 10:
                return f"Warmer tomorrow, with a high of {_t(hi1)}."
        if 12 <= now.hour < 17:  # afternoon: tonight at a glance
            night = [i for i in self._hours(d, now) if now.date().isoformat() + "T18" <= h["time"][i]
                     < (now.date() + timedelta(days=1)).isoformat() + "T07"]
            temps = [h["temperature_2m"][i] for i in night if h["temperature_2m"][i] is not None]
            if night and temps:
                sky = WMO.get(int(h["weather_code"][night[min(4, len(night) - 1)]] or 0), "").lower()
                return f"Tonight: {sky}, low of {_t(min(temps))}." if sky else f"Low of {_t(min(temps))} tonight."
        if now.hour < 17 or hi1 is None:
            return None
        # evening: tomorrow at a glance
        tomorrow = now.date() + timedelta(days=1)
        wet = [i for i, t in enumerate(h["time"]) if t.startswith(tomorrow.isoformat())
               and 6 <= int(t[11:13]) <= 21 and self._wet(d, i)]
        if wet:
            hr = int(h["time"][wet[0]][11:13])
            part = "in the morning" if hr < 12 else "in the afternoon" if hr < 17 else "in the evening"
            return f"Tomorrow: {self._what(d, wet[0])} likely {part}, high of {_t(hi1)}."
        return f"Tomorrow: {WMO.get(int(daily['weather_code'][k + 1] or 0), 'high').lower()}, high of {_t(hi1)}."

    @property
    def _imperial(self) -> bool:
        return self.app.display.units == "imperial"

    def _what(self, d, i: int) -> str:
        h = d["hourly"]
        return _kind(h["weather_code"][i]) or ("snow" if _f(h["temperature_2m"][i] or 40, self._imperial) <= 32
                                               else "rain")

    def precip(self, d, now: datetime, short: bool = False, observed: bool = True) -> str:
        """Precipitation line: 'Snow 60% at 8 PM', '10% chance of rain' (short: 'Rain 10%'), 'Snow now'."""
        h = d["hourly"]
        falling = self._falling(d, now, observed)
        if falling:
            return f"{falling.capitalize()} now"
        idx = self._hours(d, now)[:12]
        if not idx:
            return ""
        best = max(idx, key=lambda i: h["precipitation_probability"][i] or 0)
        p = h["precipitation_probability"][best] or 0
        what = self._what(d, best).capitalize()
        if p >= 20 and best != idx[0]:
            return f"{what} {p}% at {hour_label(datetime.fromisoformat(h['time'][best]))}"
        return f"{what} {p}%" if short else f"{p}% chance of {what.lower()}"

    # coldest feels-like (°F) for each piece of advice
    WEAR = [(5, "Bundle up in a heavy coat, hat, gloves and a scarf."), (20, "Wear a winter coat, hat and gloves."),
            (32, "Wear a warm coat and gloves."), (45, "Wear a warm jacket."),
            (58, "A light jacket or sweater should do."), (70, "Long sleeves or a light layer."),
            (82, "T-shirt weather."), (999, "Shorts weather; stay cool.")]

    def wear(self, d, now: datetime, observed: bool = True, tomorrow: bool = False) -> list[str]:
        """What to wear today (or tomorrow, from 7 AM), most important first: the layer, then
        umbrella or boots, then the rest."""
        imp = self._imperial
        h = d["hourly"]
        day = now.date() + timedelta(days=1 if tomorrow else 0)
        hours = [i for i, t in enumerate(h["time"]) if t.startswith(day.isoformat()) and int(t[11:13]) < 21
                 and (not tomorrow or int(t[11:13]) >= 7)]
        if not tomorrow:
            hrs = self._hours(d, now)
            hours = [i for i in hours if i in set(hrs)]
            if len(hours) < 3:
                hours = hrs[:10]
        src = h.get("apparent_temperature") or h["temperature_2m"]
        feels = [src[i] for i in hours if src[i] is not None]
        if not feels:
            return []
        lo, hi = min(feels), max(feels)
        lf, hf = _f(lo, imp), _f(hi, imp)
        base = next(s for limit, s in self.WEAR if lf <= limit)
        out = [f"Tomorrow: {base[0].lower()}{base[1:]}" if tomorrow else base]
        falling = None if tomorrow else self._falling(d, now, observed)
        wet = [i for i in hours if (h["precipitation_probability"][i] or 0) >= 40]
        if falling or wet:
            what = falling or self._what(d, wet[0])
            at = "now" if falling else f"likely {when(datetime.fromisoformat(h['time'][wet[0]]), now)}"
            out.append(f"Boots: snow {at}." if what == "snow" else f"Umbrella: {what} {at}.")
        label = "tomorrow" if tomorrow else "today"
        out.append(f"Feels like {_t(lo)} to {_t(hi)} {label}." if hf - lf >= 4 else f"Feels like {_t(lo)} {label}.")
        if hf - lf >= 18 and lf > 32:
            out.insert(1, "Dress in layers.")
        gusts = [(h.get("wind_gusts_10m") or [0] * len(h["time"]))[i] or 0 for i in hours]
        if max(gusts, default=0) >= (30 if imp else 48):
            out.append(f"Gusts up to {round(max(gusts))} {'mph' if imp else 'km/h'}.")
        k = self._day(d, day)
        if k is not None and ((d["daily"].get("uv_index_max") or [0] * (k + 1))[k] or 0) >= 6:
            out.append("Sunscreen and sunglasses.")
        return out

    def _note_parts(self, d, now: datetime, observed: bool, slot) -> list[str]:
        """What to say under current conditions at `now`: what to wear in the morning; the outlook
        during the day; in the evening, tonight's weather and what to wear tomorrow."""
        o = self.options
        wear = o.wear and slot.get("wear", True)
        if wear and when_ok({"hours": o.wear_hours}, now):
            return self.wear(d, now, observed)
        out = self.outlook(d, now, observed)
        if wear and when_ok({"hours": o.tomorrow_hours}, now):
            ahead = self.wear(d, now, observed, tomorrow=True)
            if ahead:
                return ([out] if out and "omorrow" not in out else []) + ahead
        return [out] if out else []

    # ------------------------------------------------------------------ text that changes by the hour
    STEP_HOURS = 18   # how far ahead the device gets its forecast sentences (overnight, at least)

    def _steps(self, ctx) -> list[tuple[datetime, bool]]:
        """(time, observed): now (the observation counts), then each coming hour (the forecast)."""
        top = ctx.now.replace(minute=0, second=0, microsecond=0)
        return [(ctx.now, True)] + [(top + timedelta(hours=k), False) for k in range(1, self.STEP_HOURS + 1)]

    def _note_lines(self, c: Canvas, width: int, d, ctx) -> list[tuple[int, list[str]]]:
        out = []
        for t, observed in self._steps(ctx):
            parts = self._note_parts(d, t, observed, ctx.slot)
            out.append((int(t.timestamp()), fit_sentences(c, parts, "callout", width, 2) if parts else []))
        return out

    @staticmethod
    def _timed(c: Canvas, ctx, x: int, bl: int, st: str, width: int, steps: list[tuple[int, str]]) -> None:
        """Text that changes as the hours pass. The device switches it on time (the steps are
        worked out here), so it stays right even if a build is hours old."""
        steps = [s for k, s in enumerate(steps) if k == 0 or s[1] != steps[k - 1][1]]
        if len(steps) == 1:
            if steps[0][1]:
                c.text(x, bl, steps[0][1], st, max_width=width)
            return
        cap = c.cap_height(st)
        ctx.live.text(Box(x, bl - cap - 3, width, cap + 8), bl, st, steps[0][1], steps=steps)

    def _chips(self, c: Canvas, d, ctx) -> list[dict]:
        cur, daily = d["current"], d["daily"]
        chips: list[dict] = []
        for a in d.get("alerts") or []:
            if a.get("event"):
                chips.append({"text": a["event"], "icon": "warning", "invert": True})
                break
        if not ctx.public:  # the display's own sensor: not on the public page
            chips.append({"text": "{in_temp}  {in_rh}", "sample": "100°  100%", "icon": "house", "live": True})
        now_iso = ctx.now.strftime("%Y-%m-%dT%H:%M")
        sunset = daily["sunset"][0]
        if now_iso < daily["sunrise"][0]:
            chips.append({"text": hm(datetime.fromisoformat(daily["sunrise"][0])), "icon": "sunrise"})
        elif now_iso < sunset:
            chips.append({"text": hm(datetime.fromisoformat(sunset)), "icon": "sunset"})
        else:
            chips.append({"text": hm(datetime.fromisoformat(daily["sunrise"][1])), "icon": "sunrise"})
        imperial = ctx.app.display.units == "imperial"
        gust = cur.get("wind_gusts_10m") or 0
        if gust >= (self.options.gust_mph if imperial else self.options.gust_mph * 1.6):
            chips.append({"text": f"Gusts {round(gust)} {'mph' if imperial else 'km/h'}", "icon": "wind"})
        if d.get("aqi") is not None and d["aqi"] >= self.options.aqi_from:
            chips.append({"text": f"AQI {round(d['aqi'])}"})
        uv = (daily.get("uv_index_max") or [None])[0]
        if uv is not None and uv >= self.options.uv_from and cur.get("is_day"):
            chips.append({"text": f"UV {round(uv)}", "icon": "uv"})
        return chips

    # ------------------------------------------------------------------ render
    def has_card(self, slot) -> bool:
        return slot.get("variant", "now") != "now"   # current conditions sit on the page, like the clock

    def render(self, c: Canvas, box: Box, data, ctx) -> None:
        variant = ctx.slot.get("variant", "now")
        {"now": self._now, "week": self._week, "hourly": self._hourly, "daily": self._daily, "chart": self._chart,
         "tile": self._tile}[variant](c, box, data, ctx)

    TOP = 88  # icon, temperature and the four lines beside it

    def measure(self, c: Canvas, width: int, data, ctx):
        variant = ctx.slot.get("variant", "now")
        if variant == "now":
            n = max(len(lines) for _, lines in self._note_lines(c, width, data, ctx))
            return self.TOP + (NOTE_LINE * n + 6 if n else 0) + 6 + CHIP_H
        if variant == "week":
            return (90, 190)
        if variant == "daily":
            return (200, 280)
        if variant == "chart":
            return (136, 160)
        if variant == "tile":
            return (96, 110)
        return 128  # hourly

    def _now(self, c: Canvas, box: Box, d, ctx) -> None:
        cur, daily = d["current"], d["daily"]
        code = int(cur["weather_code"])
        need = self.measure(c, box.w, d, ctx)
        if box.h > need + 16:  # beside the clock: centre on it
            box = Box(box.x, box.y + (box.h - need) // 2, box.w, need)
        icon_sz = 56
        icons.weather_icon(c, Box(box.x, box.y + 4, icon_sz, icon_sz), code, bool(cur.get("is_day", 1)))
        tx = box.x + icon_sz + 12
        digit_h = -style("temp_hero").pil.getbbox("0", anchor="ls")[1]
        tb = box.y + 4 + digit_h
        tw = self._live_temp(c, ctx, tx, tb, "temp_hero", "wx:temp", cur["temperature_2m"])
        sx = tx + tw + 16
        sw = box.r - sx
        steps = self._steps(ctx)
        h = d["hourly"]

        def condition(t: datetime, observed: bool) -> str:
            idx = self._hours(d, t)
            text = WMO.get(code if observed or not idx else int(h["weather_code"][idx[0]] or 0), "")
            first, _, rest = text.partition(" ")
            if rest and first in INTENSITY and c.measure(text, "headline") > sw:
                return rest[:1].upper() + rest[1:]   # "Heavy Snow" -> "Snow" rather than "Heavy Sn…"
            return text

        def high_low(t: datetime, observed: bool) -> str:
            k = self._day(d, t.date())
            return "" if k is None else \
                f"H:{_t(daily['temperature_2m_max'][k])}  L:{_t(daily['temperature_2m_min'][k])}"

        def precip(t: datetime, observed: bool) -> str:
            pr = self.precip(d, t, observed=observed)
            if c.measure(pr, "subhead") > sw:
                pr = self.precip(d, t, short=True, observed=observed)
            if c.measure(pr, "subhead") > sw:
                pr = pr.split(" at ")[0]
            return c.fit(pr, "subhead", sw)

        for bl, st, fn in ((19, "headline", condition), (40, "subhead", high_low)):
            self._timed(c, ctx, sx, box.y + bl, st, sw, [(int(t.timestamp()), c.fit(fn(t, o), st, sw))
                                                          for t, o in steps])
        feels = cur.get("apparent_temperature")
        if feels is None:
            c.text(sx, box.y + 60, f"Feels like {_t(feels)}", "subhead", max_width=sw)
        else:
            self._wx_feed(ctx)
            cap = c.cap_height("subhead")
            ctx.live.text(Box(sx, box.y + 60 - cap - 3, max(0, sw), cap + 8), box.y + 60, "subhead",
                          "Feels like {$}", source="wx:feels", value=_t(feels), chars="0123456789-°–")
        self._timed(c, ctx, sx, box.y + 80, "subhead", sw, [(int(t.timestamp()), precip(t, o)) for t, o in steps])
        y = box.y + self.TOP
        notes = self._note_lines(c, box.w, d, ctx)
        n = max(len(lines) for _, lines in notes)
        for k in range(n):
            self._timed(c, ctx, box.x, y + 16 + k * NOTE_LINE, "callout", box.w,
                        [(t, lines[k] if k < len(lines) else "") for t, lines in notes])
        if n:
            y += NOTE_LINE * n + 6
        y += 6
        x = box.x
        for ch in self._chips(c, d, ctx):
            w = chip_width(c, ch.get("sample") or ch["text"], ch.get("icon"))
            if x + w > box.r:
                continue
            chip(c, x, y, ch["text"], ch.get("icon"), invert=ch.get("invert", False),
                 live=ctx.live if ch.get("live") else None, sample=ch.get("sample"))
            x += w + 8

    @staticmethod
    def _wx_feed(ctx) -> None:
        loc = ctx.app.location
        ctx.live.feed({"wx": {"lat": loc.latitude, "lon": loc.longitude,
                              "unit": "F" if ctx.app.display.units == "imperial" else "C"}})

    def _live_temp(self, c: Canvas, ctx, x: int, bl: int, st: str, key: str, value, slack: int = 15) -> int:
        """A temperature the device keeps current (live API, worker/). Returns the width set
        aside for it: enough for any value within `slack` degrees of the build's."""
        if value is None:
            return c.text(x, bl, _t(value), st)
        self._wx_feed(ctx)
        n = round(value)
        w = max(c.measure(f"{v}°", st) for v in range(n - slack, n + slack + 1)) + 2
        top = c.cap_height(st)
        ctx.live.text(Box(x, bl - top - 3, w, top + 7), bl, st, "{$}", source=key, value=_t(value),
                      chars="0123456789-°–")
        return w

    def _week(self, c: Canvas, box: Box, d, ctx) -> None:
        if box.h >= 200 and box.w < 1.6 * box.h:  # tall and narrow (beside the chart): as a list
            return self._daily(c, box, d, ctx)
        daily = d["daily"]
        n = min(7, len(daily["time"]))
        full = box.h >= 150
        inner = self.header(c, box, "7-Day Forecast") if full else box
        col = inner.w / n
        rainy = [(daily["precipitation_probability_max"][i] or 0) >= 30 for i in range(n)]
        if not full and inner.h > 92:  # a short strip in a tall card: centre it
            inner = Box(inner.x, inner.y + (inner.h - 88) // 2, inner.w, 88)
        lab_bl = inner.y + c.cap_height("footnote_strong")
        icon_top, icon_sz = inner.y + 22, (max(28, min(40, int(col * 0.36))) if full else 26)
        hi_st, lo_st = ("callout_strong", "callout") if full and col > 90 else ("subhead_strong", "subhead")
        for i in range(n):
            cx = round(inner.x + col * (i + 0.5))
            name = "Today" if i == 0 else datetime.fromisoformat(daily["time"][i]).strftime("%a")
            c.text(cx, lab_bl, name, "footnote_strong", anchor="ms")
            icons.weather_icon(c, Box(cx - icon_sz // 2, icon_top, icon_sz, icon_sz), int(daily["weather_code"][i]))
            if rainy[i] and full:
                c.text(cx, icon_top + icon_sz + 14, f"{daily['precipitation_probability_max'][i]}%", "footnote_strong",
                       anchor="ms")
        if not full:
            for i in range(n):
                cx = round(inner.x + col * (i + 0.5))
                hi, lo = daily["temperature_2m_max"][i], daily["temperature_2m_min"][i]
                c.text(cx + 2, icon_top + icon_sz + 18, _t(hi), "subhead_strong", anchor="ms")
                c.text(cx + 2, icon_top + icon_sz + 36, _t(lo), "subhead", anchor="ms")
            return
        # full: a range bar per day on a shared scale, high above and low below
        his = [v for v in daily["temperature_2m_max"][:n] if v is not None]
        los = [v for v in daily["temperature_2m_min"][:n] if v is not None]
        tmin, tmax = min(los), max(his)
        span = max(1.0, tmax - tmin)
        top = icon_top + icon_sz + (20 if any(rainy) else 6) + 18
        bottom = inner.b - 18
        for i in range(n):
            hi, lo = daily["temperature_2m_max"][i], daily["temperature_2m_min"][i]
            if hi is None or lo is None:
                continue
            cx = round(inner.x + col * (i + 0.5))
            y_hi = round(bottom - (hi - tmin) / span * (bottom - top))
            y_lo = max(round(bottom - (lo - tmin) / span * (bottom - top)), y_hi + 8)
            c.capsule(Box(cx - 3, y_hi, 7, y_lo - y_hi))
            c.text(cx + 2, y_hi - 6, _t(hi), hi_st, anchor="ms")
            c.text(cx + 2, y_lo + 16, _t(lo), lo_st, anchor="ms")

    def _hourly(self, c: Canvas, box: Box, d, ctx) -> None:
        h = d["hourly"]
        idx = self._hours(d, ctx.now)
        inner = self.header(c, box, "Hourly Forecast", icon="clock")
        step = 2
        cols = [idx[k] for k in range(0, min(len(idx), 25), step)]
        n = max(1, min(len(cols), inner.w // 58))
        cols = cols[:n]
        cw = inner.w / n
        any_rain = any((h["precipitation_probability"][i] or 0) >= 30 for i in cols)
        for k, i in enumerate(cols):
            cx = round(inner.x + cw * (k + 0.5))
            t = datetime.fromisoformat(h["time"][i])
            lab = "Now" if k == 0 else hour_label(t)
            y = inner.y + c.cap_height("footnote_strong")
            c.text(cx, y, lab, "footnote_strong", anchor="ms")
            icons.weather_icon(c, Box(cx - 15, inner.y + 22, 30, 30), int(h["weather_code"][i]), bool(h["is_day"][i]))
            p = h["precipitation_probability"][i] or 0
            if p >= 30:
                c.text(cx, inner.y + 68, f"{p}%", "footnote_strong", anchor="ms")
            c.text(cx + 2, inner.y + (90 if any_rain else 76), _t(h["temperature_2m"][i]), "headline", anchor="ms")

    # ------------------------------------------------------------------ weather page
    def _daily(self, c: Canvas, box: Box, d, ctx) -> None:
        """Apple Weather's 10-day list: day, symbol, chance of rain, low, range bar, high."""
        daily, cur = d["daily"], d["current"]
        n = min(int(ctx.slot.get("days", 7)), len(daily["time"]))
        inner = self.header(c, box, f"{n}-Day Forecast", icon="calendar")
        his = [v for v in daily["temperature_2m_max"][:n] if v is not None]
        los = [v for v in daily["temperature_2m_min"][:n] if v is not None]
        if not his or not los:
            return
        tmin, tmax = min(los), max(his)
        span = max(1.0, tmax - tmin)
        rh = inner.h / n
        cap = c.cap_height("callout_strong")
        x_icon, x_lo = inner.x + 50, inner.x + 152
        bar_l, bar_r = x_lo + 9, inner.r - 36
        for i in range(n):
            top = inner.y + rh * i
            if i:
                c.hline(inner.x, inner.r, round(top), 1)
            cy = round(top + rh / 2)
            bl = cy + cap // 2
            name = "Today" if i == 0 else datetime.fromisoformat(daily["time"][i]).strftime("%a")
            c.text(inner.x, bl, name, "callout_strong")
            isz = min(24, int(rh) - 6)
            icons.weather_icon(c, Box(x_icon, cy - isz // 2, isz, isz), int(daily["weather_code"][i]))
            p = daily["precipitation_probability_max"][i] or 0
            if p >= 30:
                c.text(x_icon + isz + 3, bl, f"{p}%", "footnote_strong")
            hi, lo = daily["temperature_2m_max"][i], daily["temperature_2m_min"][i]
            if hi is None or lo is None:
                continue
            c.text(x_lo, bl, _t(lo), "callout", anchor="rs")
            c.text(inner.r, bl, _t(hi), "callout_strong", anchor="rs")
            c.capsule(Box(bar_l, cy - 3, bar_r - bar_l, 7), fill=None, outline=0, width=1)
            x1 = round(bar_l + (lo - tmin) / span * (bar_r - bar_l))
            x2 = max(round(bar_l + (hi - tmin) / span * (bar_r - bar_l)), x1 + 7)
            c.capsule(Box(x1, cy - 3, x2 - x1, 7))
            if i == 0 and cur.get("temperature_2m") is not None:  # where today is now
                xn = round(bar_l + (min(max(cur["temperature_2m"], lo), hi) - tmin) / span * (bar_r - bar_l))
                c.rounded(Box(xn - 5, cy - 5, 11, 11), 6, fill=255, outline=0, width=2)

    def _chart(self, c: Canvas, box: Box, d, ctx) -> None:
        """The next 24 hours as a temperature curve (dashed: what it feels like, when that's
        different), with symbols and chances of rain."""
        h = d["hourly"]
        idx = self._hours(d, ctx.now)[:25]

        def series(key: str) -> list[float]:
            out: list[float] = []
            for i in idx:
                v = (h.get(key) or [None] * (i + 1))[i]
                out.append(v if v is not None else (out[-1] if out else 0))
            return out

        temps, feels = series("temperature_2m"), series("apparent_temperature")
        show_feels = bool(idx) and max(abs(a - b) for a, b in zip(temps, feels)) >= 2
        inner = self.header(c, box, "Next 24 Hours", "– – feels like" if show_feels else None, icon="clock")
        if len(idx) < 4:
            return
        probs = [h["precipitation_probability"][i] or 0 for i in idx]
        step = 3 if inner.w >= 380 else 4
        marks = list(range(0, len(idx), step))
        pad = 18
        x_of = lambda j: inner.x + pad + (inner.w - 2 * pad) * j / (len(idx) - 1)
        lab_bl = inner.y + c.cap_height("footnote_strong")
        any_p = any(probs[j] >= 20 for j in marks)
        for j in marks:
            x = round(x_of(j))
            t = datetime.fromisoformat(h["time"][idx[j]])
            c.text(x, lab_bl, "Now" if j == 0 else hour_label(t), "footnote_strong", anchor="ms")
            icons.weather_icon(c, Box(x - 12, inner.y + 17, 24, 24), int(h["weather_code"][idx[j]]),
                               bool(h["is_day"][idx[j]]))
            if probs[j] >= 20:
                c.text(x, inner.y + 55, f"{probs[j]}%", "footnote_strong", anchor="ms")
        top = inner.y + (55 if any_p else 41) + 30
        bot = inner.b - (22 if show_feels else 6)
        lo, hi = min(temps + (feels if show_feels else [])), max(temps + (feels if show_feels else []))
        span, mid = max(6.0, hi - lo), (hi + lo) / 2
        y_of = lambda v: (top + bot) / 2 - (v - mid) / span * (bot - top)
        pts = [(x_of(j), y_of(temps[j])) for j in range(len(idx))]
        fpts = [(x_of(j), y_of(feels[j])) for j in range(len(idx))]

        def paint(dr, k):
            pp = [((x - inner.x) * k, (y - inner.y) * k) for x, y in pts]
            if show_feels:
                _dashed(dr, [((x - inner.x) * k, (y - inner.y) * k) for x, y in fpts], 7 * k, 5 * k, 2 * k)
            dr.line(pp, fill=INK, width=3 * k, joint="curve")
            for j in marks:
                x, y = pp[j]
                r1, r2 = 5 * k, 2.2 * k
                dr.ellipse((x - r1, y - r1, x + r1, y + r1), fill=INK)
                dr.ellipse((x - r2, y - r2, x + r2, y + r2), fill=PAPER)

        c.supersample(inner, paint)
        for j in marks:
            c.text(round(x_of(j)) + 1, round(y_of(temps[j])) - 11, _t(temps[j]), "callout_strong", anchor="ms")
            if show_feels and temps[j] - feels[j] >= 3:  # below the dashed line, where it's clearly apart
                c.text(round(x_of(j)) + 1, round(y_of(feels[j])) + 18, _t(feels[j]), "footnote", anchor="ms")

    def _tile(self, c: Canvas, box: Box, d, ctx) -> None:
        kind = ctx.slot.get("tile", "feels_like")
        imp = self._imperial
        cur, daily, h = d["current"], d["daily"], d["hourly"]
        icon, title = TILES[kind]
        value, unit, label, desc = "–", "", "", ""
        right = None  # painter for a drawing beside the value
        max_desc = 3
        if kind == "feels_like":
            app, t = cur.get("apparent_temperature"), cur.get("temperature_2m")
            value = _t(app)
            diff = (app or 0) - (t or 0)
            if diff <= -3:
                desc = "Wind is making it feel colder."
            elif diff >= 3:
                desc = "Humidity is making it feel warmer." if (cur.get("relative_humidity_2m") or 0) >= 60 \
                    else "Sunshine is making it feel warmer."
            else:
                desc = "Similar to the actual temperature."
        elif kind == "precipitation":
            idx = self._hours(d, ctx.now)[:24]
            amt = sum((h.get("precipitation") or [0] * len(h["time"]))[i] or 0 for i in idx)
            value = _amount(amt, imp)
            snow = [v or 0 for v in (daily.get("snowfall_sum") or [0, 0])[:2]]
            best = max(idx, key=lambda i: h["precipitation_probability"][i] or 0) if idx else None
            p = (h["precipitation_probability"][best] or 0) if best is not None else 0
            if max(snow) >= (0.1 if imp else 0.3):
                day = "today" if snow[0] >= snow[1] else "tomorrow"
                desc = f"About {max(snow):.1f}{'″' if imp else ' cm'} of snow {day}."
            elif p >= 20:
                desc = f"{self._what(d, best).capitalize()} most likely {when(datetime.fromisoformat(h['time'][best]), ctx.now)}."
            else:
                desc = "None expected in the next 24 hours."
        elif kind == "wind":
            value, unit = f"{round(cur.get('wind_speed_10m') or 0)}", "mph" if imp else "km/h"
            g = cur.get("wind_gusts_10m")
            where = "".join(w[0].upper() for w in _dir(cur.get("wind_direction_10m")).replace("north", "n ").replace(
                "south", "s ").split())  # "southwest" -> "SW"
            desc = f"Gusts to {round(g)} {unit} from the {where}." if g is not None else f"From the {where}."
            right = (lambda bx: icons.compass(c, bx, cur.get("wind_direction_10m") or 0))
            max_desc = 2
        elif kind == "humidity":
            value = f"{round(cur.get('relative_humidity_2m') or 0)}%"
            dp = cur.get("dew_point_2m")
            desc = f"The dew point is {_t(dp)} right now." if dp is not None else ""
        elif kind == "uv":
            uv = cur.get("uv_index") or 0
            value, unit = f"{round(uv)}", _uv_level(uv)
            today = [i for i in self._hours(d, ctx.now)
                     if datetime.fromisoformat(h["time"][i]).date() == ctx.now.date()
                     and ((h.get("uv_index") or [0] * len(h["time"]))[i] or 0) >= 3]
            if today:
                a = datetime.fromisoformat(h["time"][today[0]])
                b = datetime.fromisoformat(h["time"][today[-1]]) + timedelta(hours=1)
                desc = f"Use sun protection {hour_label(a)}–{hour_label(b)}."
            else:
                desc = "Low today."
        elif kind == "sun":
            now_iso = ctx.now.strftime("%Y-%m-%dT%H:%M")
            rise0, set0 = daily["sunrise"][0], daily["sunset"][0]
            if now_iso < rise0:
                icon, title, at, other = "sunrise", "Sunrise", rise0, f"Sunset {hm(datetime.fromisoformat(set0))}"
            elif now_iso < set0:
                icon, title, at, other = "sunset", "Sunset", set0, f"Sunrise {hm(datetime.fromisoformat(rise0))}"
            else:
                icon, title, at = "sunrise", "Sunrise", daily["sunrise"][1]
                other = f"Sunset {hm(datetime.fromisoformat(daily['sunset'][1]))}"
            t = datetime.fromisoformat(at)
            value, unit = hm(t, ampm=False), "AM" if t.hour < 12 else "PM"
            desc = other
        elif kind == "air":
            a = d.get("aqi")
            if a is not None:
                value, label = f"{round(a)}", _aqi_level(a)
                desc = {"Good": "Air quality is ideal for most people.",
                        "Moderate": "Fine for most; sensitive people may want to take it easy."}.get(
                    label, "Consider limiting time outdoors.")
        elif kind == "visibility":
            m = cur.get("visibility")
            if m is not None:
                dist = m / 1609.34 if imp else m / 1000
                value, unit = (f"{dist:.0f}" if dist >= 1 else f"{dist:.1f}"), ("mi" if imp else "km")
                desc = ("Perfectly clear view." if dist >= 9 else "Good visibility." if dist >= 4
                        else "Haze is reducing visibility." if dist >= 1 else "Fog is limiting visibility.")
        elif kind == "pressure":
            hpa = cur.get("pressure_msl")
            if hpa is not None:
                value, unit = (f"{hpa * 0.02953:.2f}", "inHg") if imp else (f"{hpa:.0f}", "hPa")

        # header: a small symbol and a label, like Apple Weather's tiles
        x = box.x
        if icon:
            icons.symbol(c, Box(x, box.y, 15, 15), icon)
            x += 20
        c.text(x, box.y + 13, title, "footnote_strong", max_width=box.r - x)
        vb = box.y + 24 + c.cap_height("temp_lg")
        if kind == "feels_like" and cur.get("apparent_temperature") is not None:
            vw = self._live_temp(c, ctx, box.x, vb, "temp_lg", "wx:feels", cur["apparent_temperature"])
        else:
            vw = c.text(box.x, vb, value, "temp_lg")
        if unit:
            c.text(box.x + vw + 5, vb, unit, "callout_strong")
        y = vb
        if label:
            y += 21
            c.text(box.x, y, label, "callout_strong", max_width=box.w)
        if right is not None:
            sz = min(box.h - 60, 48, box.w // 2 - 6)
            if sz >= 36:
                right(Box(box.r - sz, box.y + 16, sz, sz))
        if kind == "uv" and value != "–":  # where today's index sits on the scale
            ty = y + 10
            c.capsule(Box(box.x, ty, box.w, 6), fill=None, outline=0, width=1)
            ux = box.x + round(min(1.0, float(value) / 11) * (box.w - 10)) + 5
            c.rounded(Box(ux - 5, ty - 2, 11, 11), 6, fill=255, outline=0, width=2)
            y = ty + 6
        if desc:
            room = max(1, (box.b - y - 20) // 18 + 1)
            lines = c.wrap(desc, "footnote", box.w, max_lines=min(max_desc, room))
            for k, ln in enumerate(lines):
                c.text(box.x, box.b - 2 - (len(lines) - 1 - k) * 18, ln, "footnote")
