from __future__ import annotations

from datetime import datetime, timedelta

from kitchen import Box, Canvas, Module, fetch, register
from kitchen.module import hm, hour_label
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
NOTE_LINE = 20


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
            "forecast_days": 8, "forecast_hours": 30,
            "temperature_unit": "fahrenheit" if imperial else "celsius",
            "wind_speed_unit": "mph" if imperial else "kmh",
            "precipitation_unit": "inch" if imperial else "mm",
        }
        data = await fetch.get_json(ctx.http, "https://api.open-meteo.com/v1/forecast", params=params)
        out = {"current": data["current"], "hourly": data["hourly"], "daily": data["daily"], "aqi": None,
               "alerts": []}
        if self.options.air_quality:
            try:
                aq = await fetch.get_json(ctx.http, "https://air-quality-api.open-meteo.com/v1/air-quality",
                                          params={"latitude": loc.latitude, "longitude": loc.longitude,
                                                  "current": "us_aqi"}, retries=0)
                out["aqi"] = aq.get("current", {}).get("us_aqi")
            except Exception:  # noqa: BLE001 - optional garnish
                pass
        if self.options.alerts:
            try:
                al = await fetch.get_json(ctx.http, "https://api.weather.gov/alerts/active",
                                          params={"point": f"{loc.latitude:.4f},{loc.longitude:.4f}"},
                                          headers={"Accept": "application/geo+json"}, retries=0)
                for f in al.get("features", [])[:3]:
                    p = f.get("properties", {})
                    out["alerts"].append({"event": p.get("event"), "ends": p.get("ends") or p.get("expires"),
                                          "severity": p.get("severity")})
            except Exception:  # noqa: BLE001
                pass
        return out

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _hours(d, now: datetime) -> list[int]:
        h = d["hourly"]
        key = now.strftime("%Y-%m-%dT%H:00")
        return [i for i, t in enumerate(h["time"]) if t >= key]

    def summary(self, d, now: datetime) -> str | None:
        """One sentence about what's coming, like Apple Weather's: 'Rain likely around 3 PM.'"""
        h, daily = d["hourly"], d["daily"]
        idx = self._hours(d, now)[:12]
        prob = lambda i: h["precipitation_probability"][i] or 0
        wet = lambda i: prob(i) >= 50 or (_kind(h["weather_code"][i]) is not None and prob(i) >= 35)
        falling = _kind(d["current"]["weather_code"])
        if falling:
            for i in idx[1:]:
                if not wet(i):
                    return f"{falling.capitalize()} ending around {hour_label(datetime.fromisoformat(h['time'][i]))}."
            return f"{falling.capitalize()} continuing for the next several hours."
        for n, i in enumerate(idx):
            if wet(i):
                what = _kind(h["weather_code"][i]) or ("snow" if (h["temperature_2m"][i] or 40) <= 32 else "rain")
                if n <= 1:
                    return f"{what.capitalize()} starting soon."
                return f"{what.capitalize()} likely around {hour_label(datetime.fromisoformat(h['time'][i]))}."
        hi0, hi1 = daily["temperature_2m_max"][0], daily["temperature_2m_max"][1]
        if hi0 is not None and hi1 is not None:
            if hi1 - hi0 <= -10:
                return f"Much colder tomorrow, with a high of {_t(hi1)}."
            if hi1 - hi0 >= 10:
                return f"Warmer tomorrow, with a high of {_t(hi1)}."
        return None

    @property
    def _imperial(self) -> bool:
        return self.app.display.units == "imperial"

    def _what(self, d, i: int) -> str:
        h = d["hourly"]
        return _kind(h["weather_code"][i]) or ("snow" if _f(h["temperature_2m"][i] or 40, self._imperial) <= 32
                                               else "rain")

    def precip(self, d, now: datetime, short: bool = False) -> str:
        """Precipitation line: 'Snow 60% at 8 PM', '10% chance of rain' (short: 'Rain 10%'), 'Snow now'."""
        h = d["hourly"]
        falling = _kind(d["current"]["weather_code"])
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

    def wear(self, d, now: datetime) -> list[str]:
        """What to wear today, most important first: the layer, then umbrella/boots, then the rest."""
        imp = self._imperial
        h, daily = d["hourly"], d["daily"]
        hrs = self._hours(d, now)
        day = [i for i in hrs if (t := datetime.fromisoformat(h["time"][i])).date() == now.date() and t.hour < 21]
        idx = day if len(day) >= 3 else hrs[:10]
        src = h.get("apparent_temperature") or h["temperature_2m"]
        feels = [src[i] for i in idx if src[i] is not None]
        if not feels:
            return []
        lo, hi = min(feels), max(feels)
        lf, hf = _f(lo, imp), _f(hi, imp)
        if lf <= 5:
            base = "Bundle up: heavy coat, hat, gloves and a scarf."
        elif lf <= 20:
            base = "Wear a winter coat, hat and gloves."
        elif lf <= 32:
            base = "Wear a warm coat and gloves."
        elif lf <= 45:
            base = "Wear a warm jacket."
        elif lf <= 58:
            base = "A light jacket or sweater should do."
        elif lf <= 70:
            base = "Long sleeves or a light layer."
        elif lf <= 82:
            base = "T-shirt weather."
        else:
            base = "Shorts weather; stay cool."
        out = [base]
        falling = _kind(d["current"]["weather_code"])
        wet = [i for i in idx if (h["precipitation_probability"][i] or 0) >= 40]
        if falling or wet:
            what = falling or self._what(d, wet[0])
            when = "now" if falling else f"likely around {hour_label(datetime.fromisoformat(h['time'][wet[0]]))}"
            out.append(f"Boots: snow {when}." if what == "snow" else f"Umbrella: {what} {when}.")
        out.append(f"Feels like {_t(lo)} to {_t(hi)} today." if hf - lf >= 4 else f"Feels like {_t(lo)} today.")
        if hf - lf >= 18 and lf > 32:
            out.insert(1, "Dress in layers.")
        gusts = [g for g in (h.get("wind_gusts_10m") or [])[: len(src)] if g is not None]
        gust = max((h.get("wind_gusts_10m") or [0])[i] or 0 for i in idx) if gusts else 0
        if gust >= (30 if imp else 48):
            out.append(f"Gusts up to {round(gust)} {'mph' if imp else 'km/h'}.")
        if ((daily.get("uv_index_max") or [0])[0] or 0) >= 6:
            out.append("Sunscreen and sunglasses.")
        return out

    def _note(self, c: Canvas, width: int, d, ctx) -> tuple[str | None, list[str]]:
        """Lines under current conditions: what to wear in the morning, else the outlook."""
        if self.options.wear and ctx.slot.get("wear", True) and when_ok({"hours": self.options.wear_hours}, ctx.now):
            parts = self.wear(d, ctx.now)
            if parts:
                return "tshirt", fit_sentences(c, parts, "callout", width - 24, 2)
        s = self.summary(d, ctx.now)
        return None, ([c.fit(s, "callout", width)] if s else [])

    def _chips(self, c: Canvas, d, ctx) -> list[dict]:
        cur, daily = d["current"], d["daily"]
        chips: list[dict] = []
        for a in d.get("alerts") or []:
            if a.get("event"):
                chips.append({"text": a["event"], "icon": "warning", "invert": True})
                break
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

    TOP = 84  # icon, temperature and the four-line summary beside it

    def measure(self, c: Canvas, width: int, data, ctx):
        variant = ctx.slot.get("variant", "now")
        if variant == "now":
            _, lines = self._note(c, width, data, ctx)
            return self.TOP + (NOTE_LINE * len(lines) + 6 if lines else 0) + 6 + CHIP_H
        if variant == "week":
            return (90, 190)
        if variant == "daily":
            return (200, 280)
        if variant == "chart":
            return 150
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
        c.text(sx, box.y + 19, WMO.get(code, ""), "headline", max_width=sw)
        c.text(sx, box.y + 39, f"H:{_t(daily['temperature_2m_max'][0])}  L:{_t(daily['temperature_2m_min'][0])}",
               "subhead", max_width=sw)
        feels = cur.get("apparent_temperature")
        if feels is None:
            c.text(sx, box.y + 58, f"Feels like {_t(feels)}", "subhead", max_width=sw)
        else:
            self._wx_feed(ctx)
            cap = c.cap_height("subhead")
            ctx.live.text(Box(sx, box.y + 58 - cap - 3, max(0, sw), cap + 7), box.y + 58, "subhead",
                          "Feels like {$}", source="wx:feels", value=_t(feels), chars="0123456789-°–")
        pr = self.precip(d, ctx.now)
        if c.measure(pr, "subhead") > sw:
            pr = self.precip(d, ctx.now, short=True)
        if c.measure(pr, "subhead") > sw:
            pr = pr.split(" at ")[0]
        c.text(sx, box.y + 77, pr, "subhead", max_width=sw)
        y = box.y + self.TOP
        icon, lines = self._note(c, box.w, d, ctx)
        if lines:
            tx = box.x
            if icon:
                icons.symbol(c, Box(box.x, y + 3, 17, 17), icon)
                tx += 24
            for k, ln in enumerate(lines):
                c.text(tx, y + 16 + k * NOTE_LINE, ln, "callout")
            y += NOTE_LINE * len(lines) + 6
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
        inner = self.header(c, box, "Hourly Forecast", self.summary(d, ctx.now), icon="clock")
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
        """The next 24 hours as a temperature curve, with symbols and chances of rain."""
        h = d["hourly"]
        idx = self._hours(d, ctx.now)[:25]
        inner = self.header(c, box, "Next 24 Hours", self.summary(d, ctx.now), icon="clock")
        if len(idx) < 4:
            return
        temps = []
        for i in idx:
            v = h["temperature_2m"][i]
            temps.append(v if v is not None else (temps[-1] if temps else 0))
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
        bot = inner.b - 6
        lo, hi = min(temps), max(temps)
        span, mid = max(6.0, hi - lo), (hi + lo) / 2
        y_of = lambda v: (top + bot) / 2 - (v - mid) / span * (bot - top)
        pts = [(x_of(j), y_of(temps[j])) for j in range(len(idx))]

        def paint(dr, k):
            pp = [((x - inner.x) * k, (y - inner.y) * k) for x, y in pts]
            dr.line(pp, fill=INK, width=3 * k, joint="curve")
            for j in marks:
                x, y = pp[j]
                r1, r2 = 5 * k, 2.2 * k
                dr.ellipse((x - r1, y - r1, x + r1, y + r1), fill=INK)
                dr.ellipse((x - r2, y - r2, x + r2, y + r2), fill=PAPER)

        c.supersample(inner, paint)
        for j in marks:
            c.text(round(x_of(j)) + 1, round(y_of(temps[j])) - 11, _t(temps[j]), "callout_strong", anchor="ms")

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
                desc = f"In the next 24 hours. About {max(snow):.1f}{'″' if imp else ' cm'} of snow {day}."
            elif p >= 20:
                desc = (f"In the next 24 hours; {self._what(d, best)} most likely around "
                        f"{hour_label(datetime.fromisoformat(h['time'][best]))}.")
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
                desc = "Low for the rest of the day."
        elif kind == "sun":
            now_iso = ctx.now.strftime("%Y-%m-%dT%H:%M")
            rise0, set0 = daily["sunrise"][0], daily["sunset"][0]
            secs = (daily.get("daylight_duration") or [0])[0] or 0
            light = f"{int(secs // 3600)}h {int(secs % 3600 // 60)}m of daylight"
            if now_iso < rise0:
                icon, title, at, other = "sunrise", "Sunrise", rise0, f"Sunset {hm(datetime.fromisoformat(set0))}"
            elif now_iso < set0:
                icon, title, at, other = "sunset", "Sunset", set0, f"Sunrise {hm(datetime.fromisoformat(rise0))}"
            else:
                icon, title, at = "sunrise", "Sunrise", daily["sunrise"][1]
                other = f"Sunset {hm(datetime.fromisoformat(daily['sunset'][1]))}"
            t = datetime.fromisoformat(at)
            value, unit = hm(t, ampm=False), "AM" if t.hour < 12 else "PM"
            desc = f"{other} · {light}."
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

        # header: a small symbol and a caps label, like Apple Weather's tiles
        x = box.x
        if icon:
            icons.symbol(c, Box(x, box.y, 13, 13), icon)
            x += 18
        c.text(x, box.y + 11, title.upper(), "caption")
        vb = box.y + 22 + c.cap_height("temp_lg")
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
            room = max(1, (box.b - y - 18) // 16 + 1)
            lines = c.wrap(desc, "footnote", box.w, max_lines=min(max_desc, room))
            for k, ln in enumerate(lines):
                c.text(box.x, box.b - 2 - (len(lines) - 1 - k) * 16, ln, "footnote")
